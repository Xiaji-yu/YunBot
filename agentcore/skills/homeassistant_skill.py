"""Home Assistant 智能家居（仅管理员）：受控的完整只读查询 + 设备控制。

安全边界（与 ssh_run / npm_update 同一信任模型）：
- 连接参数只来自 .env：``AGENT_HA_BASE_URL`` / ``AGENT_HA_TOKEN``——LLM 无法
  指定地址（无 SSRF 面），token 不进日志/返回值；不跟随重定向。
- 实体不做逐项登记：合法 ``entity_id`` 均可查询；控制仍按 domain/action
  与参数字段枚举，没有任意 service、template、fire_event 或 set_state 调用面。
- 只读面覆盖当前状态、设备能力、详细历史、事件记录与长期统计；历史/统计
  限制时间窗、单实体与输出大小，结果仍是设备侧可控文本，进 prompt 前过围栏。
- 数值/枚举参数逐项校验。
- 敏感域（lock / cover / alarm_control_panel / climate / scene）走两段确认：
  首次调用只返回确认码（TTL 120s），同参数 + 正确确认码二次调用才真正执行。
- 权限：``permission="superuser"``（schema 过滤）+ handler ``is_superuser``
  双层；``ha_control`` 另需 ``AGENT_PERMISSION_LEVEL`` ≥ medium（low 档不注册，
  handler 内复查）。
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import logging
import math
import os
import re
import secrets
import time
import urllib.parse as up
from datetime import UTC, datetime, timedelta
from difflib import SequenceMatcher

import httpx
from websockets.asyncio.client import connect

from agentcore.safety import fence_untrusted
from agentcore.skills.levels import at_least
from agentcore.skills.registry import SkillRegistry
from agentcore.tz import now as utc_now
from agentcore.workspace.utils import is_superuser

logger = logging.getLogger(__name__)

_ALLOWED_SCHEMES = {"http", "https"}
_ENTITY_RE = re.compile(r"^[a-z0-9_]+\.[a-z0-9_]+$")
_DOMAIN_RE = re.compile(r"^[a-z0-9_]+$")
_SEP_RE = re.compile(r"[\s._\-/:]+")
_CJK_RE = re.compile(r"[\u4e00-\u9fff]")
_MAC_RE = re.compile(r"^(?:[0-9a-f]{2}[:-]?){5}[0-9a-f]{2}$|^[0-9a-f]{12}$")

# 设备控制动作表：domain → 允许的 action（service 名与 action 同名）
_ACTIONS_BY_DOMAIN: dict[str, frozenset[str]] = {
    "light": frozenset({"turn_on", "turn_off", "toggle"}),
    "switch": frozenset({"turn_on", "turn_off", "toggle"}),
    "input_boolean": frozenset({"turn_on", "turn_off", "toggle"}),
    "fan": frozenset(
        {
            "turn_on",
            "turn_off",
            "toggle",
            "set_percentage",
            "set_oscillation",
            "set_direction",
        }
    ),
    "climate": frozenset(
        {
            "turn_on",
            "turn_off",
            "set_temperature",
            "set_hvac_mode",
            "set_fan_mode",
            "set_swing_mode",
            "set_humidity",
        }
    ),
    "cover": frozenset(
        {"open_cover", "close_cover", "stop_cover", "set_cover_position"}
    ),
    "lock": frozenset({"lock", "unlock"}),
    "scene": frozenset({"turn_on"}),
    "media_player": frozenset(
        {"turn_on", "turn_off", "toggle", "volume_set", "mute_volume", "select_source"}
    ),
    "humidifier": frozenset({"turn_on", "turn_off", "set_humidity"}),
    "water_heater": frozenset({"turn_on", "turn_off", "set_temperature"}),
    "vacuum": frozenset({"start", "stop", "pause", "return_to_base"}),
    "select": frozenset({"select_option"}),
    "input_number": frozenset({"set_value"}),
    "alarm_control_panel": frozenset({"arm_home", "arm_away", "disarm"}),
    "remote": frozenset({"turn_on"}),
    "siren": frozenset({"turn_on", "turn_off", "toggle"}),
}


def _num(minimum: float, maximum: float, *, integer: bool = False) -> dict:
    return {"kind": "number", "min": minimum, "max": maximum, "integer": integer}


def _str(choices: tuple[str, ...] | None = None, max_len: int = 80) -> dict:
    return {"kind": "string", "choices": choices, "max_len": max_len}


def _bool() -> dict:
    return {"kind": "boolean"}


# (domain, action) → 允许的 service_data 字段。只列常见且安全的控制参数；
# 未列出的字段一律拒绝，避免把 LLM 输出变成任意 service 调用。
_ACTION_FIELDS: dict[tuple[str, str], dict[str, dict]] = {
    ("light", "turn_on"): {
        "brightness_pct": _num(1, 100, integer=True),
        "color_temp_kelvin": _num(153, 500, integer=True),
        "transition": _num(0, 300),
    },
    ("fan", "set_percentage"): {"percentage": _num(0, 100)},
    ("fan", "set_oscillation"): {"oscillation": _bool()},
    ("fan", "set_direction"): {"direction": _str(("forward", "reverse"))},
    ("climate", "set_temperature"): {"temperature": _num(5, 35)},
    ("climate", "set_hvac_mode"): {
        "hvac_mode": _str(("off", "heat", "cool", "auto", "dry", "fan_only"))
    },
    ("climate", "set_fan_mode"): {
        "fan_mode": _str(
            ("off", "on", "auto", "low", "medium", "high", "quiet", "turbo")
        )
    },
    ("climate", "set_swing_mode"): {"swing_mode": _str(("off", "on", "auto"))},
    ("climate", "set_humidity"): {"humidity": _num(0, 100)},
    ("cover", "set_cover_position"): {"position": _num(0, 100, integer=True)},
    ("media_player", "volume_set"): {"volume": _num(0, 100)},
    ("media_player", "mute_volume"): {"mute_volume": _bool()},
    ("media_player", "select_source"): {"source": _str()},
    ("humidifier", "set_humidity"): {"humidity": _num(0, 100)},
    ("water_heater", "set_temperature"): {"temperature": _num(10, 80)},
    ("select", "select_option"): {"option": _str()},
    ("input_number", "set_value"): {"value": _num(-1_000_000, 1_000_000)},
}

# 需要两段确认的域：误操作代价高（开门/开锁/改温控/触发场景）
_SENSITIVE_DOMAINS = frozenset(
    {"lock", "cover", "alarm_control_panel", "climate", "scene"}
)

_TIMEOUT = 10.0
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024
_MAX_OUTPUT_CHARS = 4000
_DEFAULT_LIMIT = 20
_MAX_LIMIT = 100
_MAX_OFFSET = 1_000_000
_QUERY_MAX_LEN = 100
_AREA_MAX_LEN = 80
_DEVICE_CLASS_MAX_LEN = 64
_CONFIRM_TTL = 120
_HISTORY_MAX_DAYS = 31
_LOGBOOK_MAX_DAYS = 31
_STATISTICS_MAX_DAYS = 366
_REGISTRY_TTL = 300.0
_REGISTRY_FAILURE_TTL = 30.0
_REGISTRY_WS_TIMEOUT = 2.0
_REGISTRY_STABLE_PLACEHOLDERS = frozenset(
    {
        "unknown",
        "unknownserial",
        "none",
        "null",
        "nil",
        "na",
        "unavailable",
        "unset",
        "undefined",
        "invalid",
        "default",
        "placeholder",
        "notavailable",
        "noserial",
        "empty",
    }
)
_FUZZY_MAX_CANDIDATES = 96
_SUGGESTION_MAX_CANDIDATES = 128

# (base_url + token/permission context fingerprint) →
# (fetched_monotonic, entity_id → {entity_name, device_name, area_name})
# None 表示最近一次读取失败（权限不足/WS 不可用），按短 TTL 缓存避免重复等待。
_REGISTRY_CACHE: dict[str, tuple[float, dict[str, dict[str, str]] | None]] = {}
_REGISTRY_INFLIGHT: dict[str, asyncio.Task[dict[str, dict[str, str]] | None]] = {}

_STATE_ATTRS = (
    "friendly_name",
    "unit_of_measurement",
    "state_class",
    "brightness",
    "color_temp_kelvin",
    "temperature",
    "current_temperature",
    "hvac_mode",
    "hvac_action",
    "position",
    "current_position",
    "battery_level",
    "device_class",
)

_CAPABILITY_ATTRS = (
    "friendly_name",
    "unit_of_measurement",
    "state_class",
    "options",
    "min",
    "max",
    "step",
    "hvac_modes",
    "fan_modes",
    "swing_modes",
    "source_list",
    "operation_list",
    "supported_features",
)

# key=(user_id, entity_id, action, canonical_payload_json) → {"token", "ts"}；
# 单事件循环内读写在第一个 await 之前完成，天然原子（与 proc_kill 同构）。
_PENDING: dict[tuple[str, str, str, str], dict] = {}

_warned_bad_base = False


def _base_url() -> str:
    """``AGENT_HA_BASE_URL`` 归一化；非法返回空串（整体 fail-closed）。"""
    global _warned_bad_base
    raw = (os.getenv("AGENT_HA_BASE_URL") or "").strip().rstrip("/")
    if not raw:
        return ""
    try:
        parsed = up.urlsplit(raw)
    except ValueError:
        parsed = None
    ok = bool(parsed) and (
        parsed.scheme.lower() in _ALLOWED_SCHEMES
        and bool(parsed.hostname)
        and not parsed.username
        and not parsed.password
        and not parsed.query
        and not parsed.fragment
    )
    if not ok:
        if not _warned_bad_base:
            _warned_bad_base = True
            logger.warning(
                "AGENT_HA_BASE_URL 形态非法（需 http/https、不带凭据/查询串），"
                "Home Assistant 技能整体禁用"
            )
        return ""
    return raw


def _token() -> str:
    return (os.getenv("AGENT_HA_TOKEN") or "").strip()


def _configured() -> bool:
    return bool(_base_url() and _token())


def _make_client() -> httpx.AsyncClient:
    # 与 WebSocket 的 proxy=None 一致：不读取系统代理，避免凭据经过代理。
    return httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False, trust_env=False)


async def _request(
    method: str,
    path: str,
    payload: dict | None = None,
    params: dict[str, str] | None = None,
) -> tuple[int, object | None, str]:
    """调用 HA REST API；返回 (status, json, error)。错误信息不含 URL/token。"""
    base, token = _base_url(), _token()
    if not base or not token:
        return (
            0,
            None,
            "未配置 AGENT_HA_BASE_URL / AGENT_HA_TOKEN，智能家居技能已关闭。",
        )
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json",
    }
    try:
        client = _make_client()
        async with client:
            async with client.stream(
                method,
                f"{base}{path}",
                headers=headers,
                json=payload,
                params=params,
            ) as resp:
                status = resp.status_code
                chunks: list[bytes] = []
                size = 0
                async for chunk in resp.aiter_bytes(65536):
                    size += len(chunk)
                    if size > _MAX_RESPONSE_BYTES:
                        return status, None, "Home Assistant 响应过大，已拒绝处理"
                    chunks.append(chunk)
                body = b"".join(chunks)
    except httpx.TimeoutException:
        return 0, None, f"请求 Home Assistant 超时（{_TIMEOUT:.0f}s）"
    except httpx.HTTPError:
        return 0, None, "无法连接 Home Assistant（检查 AGENT_HA_BASE_URL 与网络）"

    if 300 <= status < 400:
        return (
            status,
            None,
            "Home Assistant 返回了重定向：请把 AGENT_HA_BASE_URL 直接配成最终地址",
        )
    if status in (401, 403):
        return status, None, "认证失败（AGENT_HA_TOKEN 无效或权限不足）"
    if status == 404:
        return status, None, "实体不存在（检查 entity_id 拼写）"
    if status >= 400:
        return status, None, f"Home Assistant 返回 HTTP {status}"
    if not body:
        return status, None, ""
    try:
        return status, json.loads(body), ""
    except ValueError:
        return status, None, "Home Assistant 响应不是合法 JSON"


def _websocket_url() -> str:
    base = _base_url()
    if not base:
        return ""
    parsed = up.urlsplit(base)
    scheme = "wss" if parsed.scheme.lower() == "https" else "ws"
    path = f"{parsed.path.rstrip('/')}/api/websocket"
    return up.urlunsplit((scheme, parsed.netloc, path, "", ""))


async def _ws_call(command: str, message: dict) -> tuple[object | None, str]:
    """通过 HA WebSocket 执行一个只读 recorder 命令。"""
    base, token = _base_url(), _token()
    url = _websocket_url()
    if not base or not token or not url:
        return None, "未配置 AGENT_HA_BASE_URL / AGENT_HA_TOKEN，智能家居技能已关闭。"
    try:
        command_sent = False
        async with asyncio.timeout(_TIMEOUT):
            async with connect(
                url,
                open_timeout=_TIMEOUT,
                close_timeout=1,
                max_size=_MAX_RESPONSE_BYTES,
                proxy=None,
            ) as ws:
                first = json.loads(await asyncio.wait_for(ws.recv(), _TIMEOUT))
                if not isinstance(first, dict) or first.get("type") != "auth_required":
                    return None, "Home Assistant WebSocket 握手失败"
                await ws.send(json.dumps({"type": "auth", "access_token": token}))
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), _TIMEOUT))
                    if not isinstance(msg, dict):
                        continue
                    if msg.get("type") == "auth_invalid":
                        return None, "认证失败（AGENT_HA_TOKEN 无效或权限不足）"
                    if msg.get("type") == "auth_ok":
                        break
                command_sent = True
                await ws.send(json.dumps({"id": 1, "type": command, **message}))
                while True:
                    msg = json.loads(await asyncio.wait_for(ws.recv(), _TIMEOUT))
                    if not isinstance(msg, dict) or msg.get("id") != 1:
                        continue
                    if msg.get("type") != "result":
                        continue
                    if not msg.get("success"):
                        err = msg.get("error")
                        code = err.get("code") if isinstance(err, dict) else None
                        return (
                            None,
                            f"Home Assistant 拒绝命令（{code or 'unknown_error'}）",
                        )
                    return msg.get("result"), ""
    except TimeoutError:
        if command_sent:
            # 命令可能已被 HA 执行，不能返回普通失败让引擎重放。
            return (
                None,
                f"uncertain: 请求 Home Assistant WebSocket 超时（{_TIMEOUT:.0f}s），结果不确定，请勿重复执行。",
            )
        return None, f"请求 Home Assistant WebSocket 超时（{_TIMEOUT:.0f}s）"
    except Exception:
        # 不泄漏底层异常：其中可能带 URL/token。
        return None, "无法连接 Home Assistant WebSocket（检查地址、网络与凭据）"


def _format_state(state: dict) -> str:
    eid = str(state.get("entity_id") or "?")
    attrs = state.get("attributes")
    if not isinstance(attrs, dict):
        attrs = {}
    name = str(attrs.get("friendly_name") or "").replace("\n", " ")[:60]
    parts = [str(state.get("state") or "unknown")]
    for key in _STATE_ATTRS:
        if key == "friendly_name" or key not in attrs:
            continue
        value = attrs[key]
        if isinstance(value, dict | list):
            continue
        parts.append(f"{key}={str(value).replace(chr(10), ' ')[:60]}")
    line = eid + (f"（{name}）" if name else "") + "：" + "，".join(parts)
    return line[:300]


def _line_text(value: object, limit: int = 80) -> str:
    return str(value or "").replace("\r", " ").replace("\n", " ")[:limit]


def _state_attrs(state: dict) -> dict:
    attrs = state.get("attributes")
    return attrs if isinstance(attrs, dict) else {}


def _validate_text(raw: object, name: str, max_len: int) -> tuple[str, str]:
    if raw is None:
        return "", ""
    if not isinstance(raw, str):
        return "", f"参数错误：{name} 必须是字符串"
    text = raw.strip()
    if len(text) > max_len:
        return "", f"参数错误：{name} 过长（最多 {max_len} 字符）"
    return text, ""


def _parse_int_param(
    raw: object,
    name: str,
    *,
    minimum: int,
    maximum: int,
    default: int,
) -> tuple[int | None, str]:
    if raw is None or raw == "":
        return default, ""
    if isinstance(raw, bool):
        return None, f"参数错误：{name} 必须是整数"
    if isinstance(raw, float) and not raw.is_integer():
        return None, f"参数错误：{name} 必须是整数"
    try:
        value = int(raw)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None, f"参数错误：{name} 必须是整数"
    if not minimum <= value <= maximum:
        return None, f"参数错误：{name} 需在 {minimum}~{maximum} 之间"
    return value, ""


def _normalize_mac(value: object) -> str:
    raw = _line_text(value, 80).strip().casefold()
    if not raw or not _MAC_RE.fullmatch(raw):
        return ""
    return re.sub(r"[^0-9a-f]", "", raw)


def _usable_stable_norm(norm: str) -> bool:
    return bool(norm and norm not in _REGISTRY_STABLE_PLACEHOLDERS and norm.strip("0"))


def _stable_keys_from_pairs(raw: object) -> set[str]:
    keys: set[str] = set()
    if not isinstance(raw, list):
        return keys
    for pair in raw:
        if not isinstance(pair, list | tuple) or len(pair) < 2:
            continue
        kind = _line_text(pair[0], 40).strip().casefold()
        value = _line_text(pair[1], 120).strip()
        if not kind or not value:
            continue
        mac = _normalize_mac(value)
        if mac:
            keys.add(f"mac:{mac}")
            continue
        if any(token in kind for token in ("serial", "imei", "uuid")) or kind == "sn":
            norm = re.sub(r"[^0-9a-z]+", "", value.casefold())
            if not _usable_stable_norm(norm):
                continue
            keys.add(f"stable:{kind}:{norm}")
    return keys


def _state_mac_key(state: dict) -> str:
    attrs = _state_attrs(state)
    for key in ("mac", "mac_address", "device_mac", "wifi_mac"):
        mac = _normalize_mac(attrs.get(key))
        if mac:
            return f"mac:{mac}"
    return ""


def _platform_priority() -> tuple[str, ...]:
    raw = os.getenv("AGENT_HA_PLATFORM_PRIORITY") or ""
    out: list[str] = []
    for part in re.split(r"[,;\s]+", raw.strip().casefold()):
        if part and _DOMAIN_RE.match(part) and part not in out:
            out.append(part)
    return tuple(out)


def _platform_rank(platform: str, priority: tuple[str, ...]) -> tuple[int, str]:
    low = platform.casefold()
    try:
        rank = priority.index(low)
    except ValueError:
        rank = len(priority)
    return rank, low


def _state_usable(state: dict) -> bool:
    value = str(state.get("state") or "").strip().casefold()
    return value not in {"", "unavailable", "unknown"}


def _state_value_display(state: dict) -> str:
    raw = state.get("state")
    value = _line_text("unknown" if raw in (None, "") else raw, 80)
    unit = _line_text(_state_attrs(state).get("unit_of_measurement"), 20)
    if unit and _state_usable(state):
        return f"{value}{unit}"
    return value


def _state_values_equal(left: dict, right: dict) -> bool:
    a = str(left.get("state") or "").strip()
    b = str(right.get("state") or "").strip()
    try:
        fa, fb = float(a), float(b)
        if math.isfinite(fa) and math.isfinite(fb):
            return fa == fb
    except ValueError:
        pass
    return a.casefold() == b.casefold()


async def _registry_command(command: str) -> object | None:
    try:
        result, err = await asyncio.wait_for(
            _ws_call(command, {}), timeout=_REGISTRY_WS_TIMEOUT
        )
    except TimeoutError:
        return None
    if err:
        return None
    return result


async def _fetch_registries() -> dict[str, dict[str, str]] | None:
    """并行读取 HA 区域/设备/实体注册表，共用总 deadline。"""
    commands = (
        "config/area_registry/list",
        "config/device_registry/list",
        "config/entity_registry/list",
    )
    try:
        async with asyncio.timeout(_REGISTRY_WS_TIMEOUT):
            areas_raw, devices_raw, entities_raw = await asyncio.gather(
                *(_registry_command(command) for command in commands)
            )
    except TimeoutError:
        return None
    if not (
        isinstance(areas_raw, list)
        and isinstance(devices_raw, list)
        and isinstance(entities_raw, list)
    ):
        return None

    areas: dict[str, str] = {}
    for item in areas_raw:
        if not isinstance(item, dict) or not item.get("area_id"):
            continue
        areas[str(item["area_id"])] = _line_text(item.get("name"), 80)

    devices: dict[str, dict[str, str]] = {}
    for item in devices_raw:
        if not isinstance(item, dict) or not item.get("id"):
            continue
        device_name = _line_text(
            item.get("name_by_user") or item.get("name"), 80
        ).strip()
        manufacturer = _line_text(item.get("manufacturer"), 80).strip()
        model = _line_text(item.get("model"), 80).strip()
        device_area = areas.get(str(item.get("area_id") or ""), "")
        stable_keys = _stable_keys_from_pairs(item.get("connections")) | (
            _stable_keys_from_pairs(item.get("identifiers"))
        )
        fallback_key = ""
        if manufacturer and model and device_area and device_name:
            fallback_key = "|".join(
                _line_text(part, 80).strip().casefold()
                for part in (manufacturer, model, device_area, device_name)
            )
        devices[str(item["id"])] = {
            "name": device_name,
            "manufacturer": manufacturer,
            "model": model,
            "area_name": device_area,
            "stable_keys": " ".join(sorted(stable_keys)),
            "fallback_key": fallback_key,
        }

    entities: dict[str, dict[str, str]] = {}
    for item in entities_raw:
        if not isinstance(item, dict):
            continue
        eid = str(item.get("entity_id") or "").strip().lower()
        if not eid:
            continue
        device_id = str(item.get("device_id") or "").strip()
        device = devices.get(device_id, {})
        area_name = areas.get(str(item.get("area_id") or ""), "") or device.get(
            "area_name", ""
        )
        raw_aliases = item.get("aliases")
        aliases = (
            " ".join(str(alias) for alias in raw_aliases if isinstance(alias, str))
            if isinstance(raw_aliases, list)
            else ""
        )
        original_name = _line_text(item.get("original_name"), 80)
        entities[eid] = {
            "entity_name": _line_text(item.get("name") or original_name, 80),
            "original_name": original_name,
            "device_name": device.get("name", ""),
            "area_name": area_name,
            "aliases": _line_text(aliases, 160),
            "hidden": "1" if item.get("hidden_by") is not None else "",
            "platform": _line_text(item.get("platform"), 80).strip().casefold(),
            "device_id": device_id,
            "entity_category": _line_text(item.get("entity_category"), 40)
            .strip()
            .casefold(),
            "stable_keys": device.get("stable_keys", ""),
            "fallback_key": device.get("fallback_key", ""),
        }
    return entities


def _registry_cache_key(base: str, token: str) -> str:
    token_fp = hashlib.sha256(token.encode("utf-8")).hexdigest()[:16]
    level = (os.getenv("AGENT_PERMISSION_LEVEL") or "").strip().casefold()
    return f"{base}|token={token_fp}|level={level}"


async def _fetch_and_cache_registries(
    key: str,
) -> dict[str, dict[str, str]] | None:
    try:
        try:
            data = await _fetch_registries()
        except TimeoutError:
            data = None
        _REGISTRY_CACHE[key] = (time.monotonic(), data)
        return data
    finally:
        current = asyncio.current_task()
        if _REGISTRY_INFLIGHT.get(key) is current:
            _REGISTRY_INFLIGHT.pop(key, None)


async def _load_registries() -> dict[str, dict[str, str]] | None:
    base = _base_url()
    token = _token()
    if not base or not token:
        return None
    key = _registry_cache_key(base, token)
    now = time.monotonic()
    cached = _REGISTRY_CACHE.get(key)
    if cached is not None:
        fetched_at, data = cached
        ttl = _REGISTRY_TTL if data is not None else _REGISTRY_FAILURE_TTL
        if now - fetched_at < ttl:
            return data
    task = _REGISTRY_INFLIGHT.get(key)
    if task is None or task.done():
        task = asyncio.create_task(_fetch_and_cache_registries(key))
        _REGISTRY_INFLIGHT[key] = task
    return await asyncio.shield(task)


def _norm_text(value: object) -> str:
    return " ".join(part for part in _SEP_RE.split(str(value or "").casefold()) if part)


def _compact_text(value: object) -> str:
    return _SEP_RE.sub("", str(value or "").casefold())


def _query_tokens(query: str) -> list[str]:
    return [part for part in _SEP_RE.split(query.casefold()) if part]


def _char_counts(text: str) -> dict[str, int]:
    counts: dict[str, int] = {}
    for ch in text:
        counts[ch] = counts.get(ch, 0) + 1
    return counts


def _fuzzy_upper_ratio(
    a_counts: dict[str, int],
    a_len: int,
    b: str,
    b_counts: dict[str, int] | None = None,
) -> float:
    """字符多重集交集上界（不超过真实 SequenceMatcher.ratio）。"""
    b_len = len(b)
    if not a_len or not b_len:
        return 0.0
    denom = a_len + b_len
    if b_counts is None:
        b_counts = _char_counts(b)
    matches = 0
    if len(a_counts) <= len(b_counts):
        for ch, count in a_counts.items():
            other = b_counts.get(ch)
            if other:
                matches += count if count < other else other
    else:
        for ch, count in b_counts.items():
            other = a_counts.get(ch)
            if other:
                matches += count if count < other else other
    return 2.0 * matches / denom


def _fuzzy_ratio_if_plausible(
    a: str,
    a_counts: dict[str, int],
    b: str,
    b_counts: dict[str, int],
    threshold: float,
) -> float:
    la, lb = len(a), len(b)
    if not la or not lb:
        return 0.0
    if 2.0 * min(la, lb) / (la + lb) < threshold:
        return 0.0
    if _fuzzy_upper_ratio(a_counts, la, b, b_counts) < threshold:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _scope_states(
    states: list[dict],
    registries: dict[str, dict[str, str]],
    *,
    device_class: str = "",
    area_names: set[str] | None = None,
) -> list[dict]:
    dc_low = device_class.strip().casefold()
    base: list[dict] = []
    for state in states:
        if dc_low:
            dc = _state_attrs(state).get("device_class")
            if str(dc or "").casefold() != dc_low:
                continue
        if area_names is not None:
            eid = str(state.get("entity_id") or "").lower()
            entry = registries.get(eid)
            area_name = str(entry.get("area_name") or "") if entry else ""
            if area_name.casefold() not in area_names:
                continue
        base.append(state)
    return base


def _search_fields(
    state: dict, registries: dict[str, dict[str, str]]
) -> tuple[str, str, str, str, str, str]:
    eid = str(state.get("entity_id") or "").lower()
    attrs = _state_attrs(state)
    friendly = _line_text(attrs.get("friendly_name"), 80)
    entry = registries.get(eid)
    if not isinstance(entry, dict):
        entry = {}
    return (
        eid,
        friendly,
        _line_text(entry.get("entity_name"), 80),
        _line_text(entry.get("device_name"), 80),
        _line_text(entry.get("area_name"), 80),
        _line_text(entry.get("aliases"), 160),
    )


def _prepare_query_score(query_low: str) -> tuple[str, str] | None:
    query_norm = _norm_text(query_low)
    query_compact = _compact_text(query_low)
    if not query_norm and not query_compact:
        return None
    return query_norm, query_compact


def _query_score_prepared(
    state: dict,
    registries: dict[str, dict[str, str]],
    query_low: str,
    tokens: list[str],
    query_norm: str,
    query_compact: str,
) -> int | None:
    if not query_norm and not query_compact:
        return None
    fields = _search_fields(state, registries)
    if len(tokens) == 1 and len(tokens[0]) > sum(len(f) for f in fields):
        return None
    eid_low = fields[0].casefold()
    names = [name.casefold() for name in fields[1:] if name]
    eid_norm = _norm_text(eid_low)
    eid_compact = _compact_text(eid_low)
    name_norms = [(_norm_text(name), _compact_text(name)) for name in names]

    def same(norm: str, compact: str) -> bool:
        return norm == query_norm or (bool(query_compact) and compact == query_compact)

    def prefix(norm: str, compact: str) -> bool:
        return norm.startswith(query_norm) or (
            bool(query_compact) and compact.startswith(query_compact)
        )

    def contains(norm: str, compact: str) -> bool:
        return query_norm in norm or (bool(query_compact) and query_compact in compact)

    if eid_low == query_low or same(eid_norm, eid_compact):
        return 0
    if any(
        name == query_low or same(norm, compact)
        for name, (norm, compact) in zip(names, name_norms, strict=True)
    ):
        return 1
    if eid_low.startswith(query_low) or prefix(eid_norm, eid_compact):
        return 2
    if any(
        name.startswith(query_low) or prefix(norm, compact)
        for name, (norm, compact) in zip(names, name_norms, strict=True)
    ):
        return 3
    if query_low in eid_low or contains(eid_norm, eid_compact):
        return 4
    if any(
        query_low in name or contains(norm, compact)
        for name, (norm, compact) in zip(names, name_norms, strict=True)
    ):
        return 5
    haystack = " ".join([eid_norm, *(norm for norm, _ in name_norms)])
    compact_haystack = _compact_text(" ".join([eid_low, *names]))
    if tokens and (
        all(token in haystack for token in tokens)
        or all(
            _compact_text(token) in compact_haystack
            for token in tokens
            if _compact_text(token)
        )
    ):
        return 6
    return None


def _query_score(
    state: dict,
    registries: dict[str, dict[str, str]],
    query_low: str,
    tokens: list[str],
) -> int | None:
    prepared = _prepare_query_score(query_low)
    if prepared is None:
        return None
    return _query_score_prepared(
        state, registries, query_low, tokens, prepared[0], prepared[1]
    )


def _prepare_fuzzy_query(
    query: str,
) -> list[tuple[str, float, dict[str, int], str, dict[str, int] | None]] | None:
    query_tokens = _query_tokens(query)
    if not query_tokens or not _norm_text(query):
        return None
    prepared: list[tuple[str, float, dict[str, int], str, dict[str, int] | None]] = []
    for token in dict.fromkeys(query_tokens):
        is_cjk = bool(_CJK_RE.search(token))
        if len(token) < (2 if is_cjk else 4):
            return None
        threshold = 0.65 if is_cjk else 0.78
        token_compact = _compact_text(token)
        token_counts = _char_counts(token)
        compact_counts = (
            _char_counts(token_compact)
            if token_compact and token_compact != token
            else None
        )
        prepared.append((token, threshold, token_counts, token_compact, compact_counts))
    return prepared


def _fuzzy_match_score_prepared(
    state: dict,
    registries: dict[str, dict[str, str]],
    prepared: list[tuple[str, float, dict[str, int], str, dict[str, int] | None]],
) -> int | None:
    fields = _search_fields(state, registries)
    max_field_len = max((len(field) for field in fields), default=0)
    if max_field_len <= 0:
        return None
    possible = False
    for token, threshold, _, token_compact, compact_counts in prepared:
        if (
            token
            and 2.0 * min(len(token), max_field_len) / (len(token) + max_field_len)
            >= threshold
        ) or (
            compact_counts is not None
            and 2.0
            * min(len(token_compact), max_field_len)
            / (len(token_compact) + max_field_len)
            >= threshold
        ):
            possible = True
            break
    if not possible:
        return None
    candidates: list[str] = []
    seen: set[str] = set()
    for field in fields:
        for part in _query_tokens(field):
            if part and part not in seen:
                seen.add(part)
                candidates.append(part)
        compact = _compact_text(field)
        if compact and compact not in seen:
            seen.add(compact)
            candidates.append(compact)
        if len(candidates) >= _FUZZY_MAX_CANDIDATES:
            break
    candidates = candidates[:_FUZZY_MAX_CANDIDATES]
    if not candidates:
        return None
    candidate_counts: dict[str, dict[str, int]] = {}
    covered = 0
    best_overall = 0.0
    for token, threshold, token_counts, token_compact, compact_counts in prepared:
        if (
            token
            and 2.0 * min(len(token), max_field_len) / (len(token) + max_field_len)
            < threshold
            and (
                compact_counts is None
                or 2.0
                * min(len(token_compact), max_field_len)
                / (len(token_compact) + max_field_len)
                < threshold
            )
        ):
            continue
        best = 0.0
        for candidate in candidates:
            cand_len = len(candidate)
            len_ok = (
                bool(token)
                and cand_len > 0
                and 2.0 * min(len(token), cand_len) / (len(token) + cand_len)
                >= threshold
            )
            if not len_ok and compact_counts is not None:
                len_ok = (
                    2.0
                    * min(len(token_compact), cand_len)
                    / (len(token_compact) + cand_len)
                    >= threshold
                )
            if not len_ok:
                continue
            cand_counts = candidate_counts.get(candidate)
            if cand_counts is None:
                cand_counts = _char_counts(candidate)
                candidate_counts[candidate] = cand_counts
            ratio = _fuzzy_ratio_if_plausible(
                token, token_counts, candidate, cand_counts, threshold
            )
            if compact_counts is not None:
                ratio = max(
                    ratio,
                    _fuzzy_ratio_if_plausible(
                        token_compact,
                        compact_counts,
                        candidate,
                        cand_counts,
                        threshold,
                    ),
                )
            if ratio > best:
                best = ratio
            if best >= 0.98:
                break
        if best >= threshold:
            covered += 1
            best_overall = max(best_overall, best)
    if covered == 0:
        return None
    if len(prepared) > 1 and covered * 2 < len(prepared):
        return None
    return 20 + int((1.0 - best_overall) * 10)


def _fuzzy_match_score(
    state: dict,
    registries: dict[str, dict[str, str]],
    query: str,
) -> int | None:
    """直接匹配为空时的拼写容错：按分词与去分隔符形式做近似匹配。"""
    prepared = _prepare_fuzzy_query(query)
    if prepared is None:
        return None
    return _fuzzy_match_score_prepared(state, registries, prepared)


def _filter_states(
    states: list[dict],
    registries: dict[str, dict[str, str]],
    *,
    query: str,
    device_class: str,
    area_names: set[str] | None = None,
) -> list[dict]:
    base = _scope_states(
        states,
        registries,
        device_class=device_class,
        area_names=area_names,
    )
    query_low = query.strip().casefold()
    if not query_low:
        return base
    tokens = _query_tokens(query)
    prepared_score = _prepare_query_score(query_low)
    direct: list[dict] = []
    if prepared_score is not None:
        direct = [
            state
            for state in base
            if _query_score_prepared(
                state,
                registries,
                query_low,
                tokens,
                prepared_score[0],
                prepared_score[1],
            )
            is not None
        ]
    if direct:
        return direct
    prepared_fuzzy = _prepare_fuzzy_query(query)
    if prepared_fuzzy is None:
        return []
    return [
        state
        for state in base
        if _fuzzy_match_score_prepared(state, registries, prepared_fuzzy) is not None
    ]


def _sort_states(
    states: list[dict],
    registries: dict[str, dict[str, str]],
    query: str,
) -> list[dict]:
    if not query.strip():
        return sorted(states, key=lambda st: str(st.get("entity_id") or ""))
    query_low = query.casefold()
    tokens = _query_tokens(query)
    prepared_score = _prepare_query_score(query_low)
    prepared_fuzzy = _prepare_fuzzy_query(query)

    def key(state: dict) -> tuple[int, str]:
        score = (
            _query_score_prepared(
                state,
                registries,
                query_low,
                tokens,
                prepared_score[0],
                prepared_score[1],
            )
            if prepared_score is not None
            else None
        )
        if score is None and prepared_fuzzy is not None:
            score = _fuzzy_match_score_prepared(state, registries, prepared_fuzzy)
        if score is None:
            score = 99
        eid = str(state.get("entity_id") or "")
        entry = registries.get(eid.lower())
        if entry and entry.get("hidden"):
            score += 20
        return (score, eid)

    return sorted(states, key=key)


def _available_areas(registries: dict[str, dict[str, str]]) -> dict[str, str]:
    areas: dict[str, str] = {}
    for entry in registries.values():
        name = _line_text(entry.get("area_name"), 80)
        if name:
            areas.setdefault(name.casefold(), name)
    return areas


def _resolve_area_names(
    query: str, registries: dict[str, dict[str, str]]
) -> tuple[set[str], str, list[str]]:
    areas = _available_areas(registries)
    names = sorted(areas.values(), key=str.casefold)
    if not names:
        return set(), "", []
    q_low = query.strip().casefold()
    exact = [name for name in names if name.casefold() == q_low]
    if exact:
        return {name.casefold() for name in exact}, "", names
    substring = [
        name
        for name in names
        if q_low and (q_low in name.casefold() or name.casefold() in q_low)
    ]
    if substring:
        return {name.casefold() for name in substring}, "", names
    scored = sorted(
        (
            (SequenceMatcher(None, q_low, name.casefold()).ratio(), name)
            for name in names
        ),
        key=lambda item: (-item[0], item[1].casefold()),
    )
    best_ratio, best_name = scored[0]
    threshold = 0.6 if _CJK_RE.search(q_low) else 0.75
    if q_low and best_ratio >= threshold:
        note = f"区域「{_line_text(query, 40)}」按近似匹配到「{best_name}」"
        return {best_name.casefold()}, note, names
    return set(), "", names


def _query_suggestions(
    states: list[dict],
    registries: dict[str, dict[str, str]],
    query: str,
    limit: int = 3,
    *,
    device_class: str = "",
    area_names: set[str] | None = None,
) -> list[str]:
    query_low = query.strip().casefold()
    if not query_low:
        return []
    query_norm = _norm_text(query_low)
    query_compact = _compact_text(query_low)
    if not query_norm and not query_compact:
        return []
    scoped = _scope_states(
        states,
        registries,
        device_class=device_class,
        area_names=area_names,
    )
    query_len = len(query_low)
    query_counts = _char_counts(query_low)
    compact_len = len(query_compact)
    compact_counts = _char_counts(query_compact) if query_compact else {}

    def bounded_upper(counts: dict[str, int], text_len: int, text: str) -> float:
        if not text_len or not text:
            return 0.0
        other_len = len(text)
        if 2.0 * min(text_len, other_len) / (text_len + other_len) < 0.45:
            return 0.0
        return _fuzzy_upper_ratio(counts, text_len, text)

    candidates: list[tuple[float, str, str, tuple[str, ...]]] = []
    for state in scoped:
        fields = _search_fields(state, registries)
        eid = fields[0]
        best_upper = 0.0
        for field in fields:
            if not field:
                continue
            field_low = field.casefold()
            if query_low in field_low or field_low in query_low:
                best_upper = 1.0
                break
            best_upper = max(
                best_upper, bounded_upper(query_counts, query_len, field_low)
            )
            for part in _query_tokens(field_low):
                best_upper = max(
                    best_upper, bounded_upper(query_counts, query_len, part)
                )
            if query_compact:
                field_compact = _compact_text(field_low)
                if field_compact:
                    best_upper = max(
                        best_upper,
                        bounded_upper(compact_counts, compact_len, field_compact),
                    )
        if best_upper >= 0.45:
            candidates.append((best_upper, eid, fields[1], fields))
    candidates.sort(key=lambda item: (-item[0], item[1]))
    scored: list[tuple[float, str, str]] = []
    for _, eid, friendly, fields in candidates[:_SUGGESTION_MAX_CANDIDATES]:
        best = 0.0
        for field in fields:
            if not field:
                continue
            field_low = field.casefold()
            if query_low in field_low or field_low in query_low:
                best = max(best, 0.9)
            best = max(best, SequenceMatcher(None, query_low, field_low).ratio())
            for candidate in _query_tokens(field_low):
                best = max(best, SequenceMatcher(None, query_low, candidate).ratio())
            field_compact = _compact_text(field_low)
            if query_compact and field_compact:
                best = max(
                    best,
                    SequenceMatcher(None, query_compact, field_compact).ratio(),
                )
        if best >= 0.45:
            scored.append((best, eid, friendly))
    scored.sort(key=lambda item: (-item[0], item[1]))
    return [
        eid + (f"（{friendly}）" if friendly else "")
        for _, eid, friendly in scored[:limit]
    ]


def _area_not_found_text(query: str, available: list[str]) -> str:
    label = _line_text(query, 40)
    if available:
        shown = "、".join(available[:20])
        suffix = f" 等 {len(available)} 个" if len(available) > 20 else ""
        return f"没有匹配区域「{label}」的实体；可用区域：{shown}{suffix}。可改用 domain/query。"
    return (
        f"没有匹配区域「{label}」的实体"
        "（当前实体未归属任何区域，或注册表中没有区域）；可改用 domain/query。"
    )


def _capability_key(state: dict, entry: dict[str, str]) -> tuple[str, ...]:
    eid = str(state.get("entity_id") or "").lower()
    domain = eid.split(".", 1)[0]
    attrs = _state_attrs(state)
    if domain == "sensor":
        dc = _line_text(attrs.get("device_class"), 50).strip().casefold()
        unit = _line_text(attrs.get("unit_of_measurement"), 30).strip().casefold()
        name = (
            str(entry.get("original_name") or "").strip()
            or str(entry.get("entity_name") or "").strip()
            or _line_text(attrs.get("friendly_name"), 80).strip()
        )
        norm_name = _norm_text(name)
        if not norm_name:
            return ("sensor", dc, unit, f"__eid__:{eid}")
        return ("sensor", dc, unit, norm_name)
    name = (
        str(entry.get("original_name") or "").strip()
        or str(entry.get("entity_name") or "").strip()
    )
    if not name:
        name = _line_text(attrs.get("friendly_name"), 80)
    if not name:
        return (domain, f"__eid__:{eid}")
    return (domain, _norm_text(name))


def _dedup_states(
    states: list[dict], registries: dict[str, dict[str, str]]
) -> tuple[list[dict], dict[str, dict], dict[str, int]]:
    """按物理设备身份 + 能力合并跨集成平台重复实体，保留首选平台。"""
    stats = {"merged": 0, "conflicts": 0}
    if len(states) < 2 or not registries:
        return states, {}, stats

    n = len(states)
    parent = list(range(n))
    root_macs: list[set[str]] = [set() for _ in range(n)]

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> bool:
        root_l, root_r = find(left), find(right)
        if root_l == root_r:
            return True
        macs_l, macs_r = root_macs[root_l], root_macs[root_r]
        if macs_l and macs_r and not (macs_l & macs_r):
            return False
        parent[root_r] = root_l
        root_macs[root_l] = macs_l | macs_r
        return True

    meta: list[tuple[str, tuple[str, ...]]] = []
    key_owners: dict[str, list[int]] = {}
    fallback_owners: dict[str, list[int]] = {}
    for index, state in enumerate(states):
        eid = str(state.get("entity_id") or "").lower()
        raw_entry = registries.get(eid)
        entry = raw_entry if isinstance(raw_entry, dict) else {}
        raw_keys = set(str(entry.get("stable_keys") or "").split())
        keys: set[str] = set()
        for key in raw_keys:
            if key.startswith("stable:"):
                parts = key.split(":", 2)
                if len(parts) < 3 or not _usable_stable_norm(parts[2]):
                    continue
            keys.add(key)
        state_mac = _state_mac_key(state)
        if state_mac:
            keys.add(state_mac)
        root_macs[index] = {key for key in keys if key.startswith("mac:")}
        platform = str(entry.get("platform") or "")
        fallback = str(entry.get("fallback_key") or "")
        meta.append((platform, _capability_key(state, entry)))
        if keys:
            for key in keys:
                owners = key_owners.setdefault(key, [])
                for owner in owners:
                    union(index, owner)
                owners.append(index)
        elif fallback:
            owners = fallback_owners.setdefault(fallback, [])
            for owner in owners:
                union(index, owner)
            owners.append(index)

    groups: dict[tuple[int, tuple[str, ...]], list[int]] = {}
    for index in range(n):
        groups.setdefault((find(index), meta[index][1]), []).append(index)

    priority = _platform_priority()
    keep = set(range(n))
    dedup_info: dict[str, dict] = {}
    for ids in groups.values():
        if len(ids) < 2:
            continue
        by_platform: dict[str, list[int]] = {}
        for index in ids:
            platform = meta[index][0]
            if platform:
                by_platform.setdefault(platform, []).append(index)
        if len(by_platform) < 2:
            continue
        usable_platforms = [
            platform
            for platform, platform_ids in by_platform.items()
            if any(_state_usable(states[index]) for index in platform_ids)
        ]
        if not usable_platforms:
            continue
        best = min(
            usable_platforms,
            key=lambda platform: _platform_rank(platform, priority),
        )
        best_ids = by_platform[best]
        usable_best = [i for i in best_ids if _state_usable(states[i])]
        canonical_pool = usable_best or best_ids
        canonical_index = min(
            canonical_pool,
            key=lambda i: str(states[i].get("entity_id") or ""),
        )
        canonical_state = states[canonical_index]
        canonical_eid = str(canonical_state.get("entity_id") or "").lower()
        others: list[tuple[str, str, bool]] = []
        conflict = False
        for platform, platform_ids in by_platform.items():
            if platform == best:
                continue
            for index in platform_ids:
                keep.discard(index)
                stats["merged"] += 1
                other_state = states[index]
                other_usable = _state_usable(other_state)
                if (
                    other_usable
                    and _state_usable(canonical_state)
                    and not _state_values_equal(canonical_state, other_state)
                ):
                    conflict = True
                others.append(
                    (platform, _state_value_display(other_state), other_usable)
                )
        if others:
            dedup_info[canonical_eid] = {
                "platform": best,
                "others": others,
                "conflict": conflict,
            }
            if conflict:
                stats["conflicts"] += 1

    if not dedup_info:
        return states, {}, stats
    kept = [state for index, state in enumerate(states) if index in keep]
    return kept, dedup_info, stats


def _dedup_suffix(info: dict | None) -> str:
    if not isinstance(info, dict):
        return ""
    platform = _line_text(info.get("platform"), 60)
    others = info.get("others")
    if not platform or not isinstance(others, list) or not others:
        return ""
    parts: list[str] = []
    unavailable = False
    for item in others:
        if not isinstance(item, tuple) or len(item) != 3:
            continue
        other_platform, display, usable = item
        if usable:
            parts.append(f"{other_platform}={display}")
        else:
            unavailable = True
            parts.append(f"{other_platform}=不可用（已回退）")
    if not parts:
        return ""
    if info.get("conflict"):
        return f"〔来源={platform}；{'、'.join(parts)}，数值不同〕"
    if unavailable:
        return f"〔来源={platform}；{'、'.join(parts)}〕"
    merged_names = "、".join(
        str(item[0]) for item in others if isinstance(item, tuple) and item
    )
    return f"〔来源={platform}；已合并 {merged_names}〕"


def _dedup_note(stats: dict[str, int]) -> str:
    merged = int(stats.get("merged") or 0)
    if merged <= 0:
        return ""
    note = f"去重：已合并 {merged} 个跨平台重复实体"
    conflicts = int(stats.get("conflicts") or 0)
    if conflicts:
        note += f"，{conflicts} 组数值不同（保留首选并标注另一平台值）"
    return note


def _format_state_entry(
    state: dict,
    registries: dict[str, dict[str, str]],
    dedup: dict | None = None,
    *,
    detail: str = "",
    max_len: int = 520,
) -> str:
    line = _format_state(state)
    eid = str(state.get("entity_id") or "").lower()
    entry = registries.get(eid)
    if isinstance(entry, dict):
        extras: list[str] = []
        device = _line_text(entry.get("device_name"), 40)
        area = _line_text(entry.get("area_name"), 40)
        if device:
            extras.append(f"设备={device}")
        if area:
            extras.append(f"区域={area}")
        if entry.get("hidden"):
            extras.append("已隐藏")
        if extras:
            line += "〔" + "，".join(extras) + "〕"
    body = line + detail
    suffix = _dedup_suffix(dedup)
    marker = "…（已省略）"
    if suffix:
        full = body + suffix
        if len(full) <= max_len:
            return full
        room = max_len - len(suffix)
        if room >= len(marker) + 8:
            return body[: room - len(marker)] + marker + suffix
        tail_budget = max_len - len(marker)
        if tail_budget > 0:
            return marker + suffix[-tail_budget:]
        return marker[:max_len]
    if len(body) <= max_len:
        return body
    keep = max(0, max_len - len(marker))
    return body[:keep] + marker


def _filter_desc(domain: str, query: str, device_class: str, area: str) -> str:
    parts: list[str] = []
    if domain:
        parts.append(f"domain={domain}")
    if query:
        parts.append(f"query={_line_text(query, 60)}")
    if device_class:
        parts.append(f"device_class={device_class}")
    if area:
        parts.append(f"area={_line_text(area, 40)}")
    return "，".join(parts)


def _state_summary(states: list[dict], total: int) -> str:
    groups: dict[str, list[dict]] = {}
    for state in states:
        dom = str(state.get("entity_id") or "").split(".", 1)[0]
        groups.setdefault(dom, []).append(state)
    domains = sorted(groups)
    lines: list[str] = []
    for dom in domains:
        items = sorted(groups[dom], key=lambda st: str(st.get("entity_id") or ""))
        examples: list[str] = []
        for state in items[:3]:
            eid = _line_text(state.get("entity_id") or "?", 60)
            name = _line_text(_state_attrs(state).get("friendly_name"), 30)
            examples.append(f"{eid}（{name}）" if name else eid)
        lines.append(f"{dom}：{len(items)} 个，示例：{'、'.join(examples)}")
    header = (
        f"共 {total} 个实体，涉及 {len(domains)} 个 domain"
        "（未指定筛选条件，仅返回摘要；用 query / domain / limit+offset 查看明细）："
    )
    kept = list(lines)
    while True:
        omitted = len(domains) - len(kept)
        footer = (
            f"\n…摘要过长，已截断；还有 {omitted} 个 domain 未显示，请用 domain 或 query 缩小范围。"
            if omitted
            else ""
        )
        body = header + ("\n" + "\n".join(kept) if kept else "") + footer
        if len(body) <= _MAX_OUTPUT_CHARS:
            return body
        if not kept:
            return body[: _MAX_OUTPUT_CHARS - 24] + "\n…（内容过长，已截断）"
        kept.pop()


def _denied_text(user_id: str) -> str | None:
    if not is_superuser(user_id):
        return "无权限：仅管理员可使用智能家居技能。"
    return None


def _validate_entity_id(eid: str) -> str | None:
    if not _ENTITY_RE.match(eid):
        return "参数错误：entity_id 形态不合法（形如 light.living_room）"
    return None


def _validate_domain(domain: str) -> str | None:
    if not _DOMAIN_RE.match(domain):
        return "参数错误：domain 形态不合法（形如 light）"
    return None


def _control_error_is_uncertain(status: int, err: str) -> bool:
    """控制请求可能已送达但无法确认时，禁止引擎自动重试。"""
    if status >= 500:
        return True
    if 200 <= status < 300 and err:
        return True
    # status=0 同时用于「未配置」与传输失败；前者没有发送请求，后者不确定。
    return status == 0 and bool(err) and not err.startswith("未配置")


def _parse_time(raw: str, label: str) -> tuple[datetime | None, str]:
    text = (raw or "").strip()
    if not text:
        return None, f"参数错误：缺少 {label}"
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None, f"参数错误：{label} 需为 ISO 8601 时间（含时区）"
    if dt.tzinfo is None:
        return None, f"参数错误：{label} 需含时区（如 2026-12-21T00:00:00+08:00）"
    return dt.astimezone(UTC), ""


def _api_time(dt: datetime) -> str:
    return dt.astimezone(UTC).isoformat().replace("+00:00", "Z")


def _time_bounds(
    start_time: str,
    end_time: str,
    max_days: int,
) -> tuple[datetime | None, datetime | None, str]:
    now = utc_now()
    end, err = _parse_time(end_time, "end_time") if end_time else (now, "")
    if err:
        return None, None, err
    if start_time:
        start, err = _parse_time(start_time, "start_time")
    else:
        assert end is not None
        start, err = end - timedelta(hours=24), ""
    if err:
        return None, None, err
    assert start is not None and end is not None
    if start >= end:
        return None, None, "参数错误：start_time 必须早于 end_time"
    if end - start > timedelta(days=max_days):
        return None, None, f"参数错误：时间跨度不能超过 {max_days} 天"
    if end > now + timedelta(minutes=5):
        return None, None, "参数错误：end_time 不能在未来"
    return start, end, ""


async def ha_state(
    entity_id: str = "",
    domain: str = "",
    query: str = "",
    device_class: str = "",
    area: str = "",
    limit: int | None = None,
    offset: int | None = None,
    user_id: str = "",
) -> str:
    """查询实体当前状态；精确 entity_id、条件过滤分页，或无筛选时返回摘要。"""
    denied = _denied_text(user_id)
    if denied:
        return denied

    eid = (entity_id or "").strip().lower()
    dom = (domain or "").strip().lower()
    q, err = _validate_text(query, "query", _QUERY_MAX_LEN)
    if err:
        return err
    dc, err = _validate_text(device_class, "device_class", _DEVICE_CLASS_MAX_LEN)
    if err:
        return err
    if dc:
        dc = dc.lower()
        if not _DOMAIN_RE.match(dc):
            return "参数错误：device_class 形态不合法（形如 temperature）"
    area_q, err = _validate_text(area, "area", _AREA_MAX_LEN)
    if err:
        return err
    limit_val, err = _parse_int_param(
        limit,
        "limit",
        minimum=1,
        maximum=_MAX_LIMIT,
        default=_DEFAULT_LIMIT,
    )
    if err:
        return err
    offset_val, err = _parse_int_param(
        offset,
        "offset",
        minimum=0,
        maximum=_MAX_OFFSET,
        default=0,
    )
    if err:
        return err
    assert limit_val is not None and offset_val is not None

    if eid and dom:
        return "参数错误：entity_id 与 domain 只能二选一"
    if eid:
        if q or dc or area_q or limit is not None or offset is not None:
            return (
                "参数错误：entity_id 精确查询时不要再传 "
                "query/device_class/area/limit/offset"
            )
        err = _validate_entity_id(eid)
        if err:
            return err
        _, data, err = await _request("GET", f"/api/states/{eid}")
        if err:
            return err
        if not isinstance(data, dict):
            return "Home Assistant 返回了意外的数据"
        body = _format_state(data)
        if len(body) > _MAX_OUTPUT_CHARS:
            body = body[: _MAX_OUTPUT_CHARS - 32] + "\n…（状态过长，已截断）"
        return fence_untrusted("Home Assistant 状态", body, "智能家居设备上报")

    if dom:
        err = _validate_domain(dom)
        if err:
            return err
    _, data, err = await _request("GET", "/api/states")
    if err:
        return err
    if not isinstance(data, list):
        return "Home Assistant 返回了意外的数据"
    states = [st for st in data if isinstance(st, dict)]
    if not states:
        return (
            f"Home Assistant 没有 domain 为「{dom}」的实体状态"
            if dom
            else "Home Assistant 当前没有实体状态"
        )
    total = len(states)
    if dom:
        scope_states = [
            st
            for st in states
            if str(st.get("entity_id") or "").split(".", 1)[0] == dom
        ]
        if not scope_states:
            return f"Home Assistant 没有 domain 为「{dom}」的实体状态"
    else:
        scope_states = states

    has_filter = bool(
        dom or q or dc or area_q or limit is not None or offset is not None
    )
    if not has_filter:
        body = _state_summary(states, total)
        return fence_untrusted("Home Assistant 状态", body, "智能家居设备上报")

    scope_count = len(scope_states)
    scope = f"domain={dom}" if dom else "全部 domain"
    filters_desc = _filter_desc(dom, q, dc, area_q)
    show_filters = bool(q or dc or area_q)

    registries = await _load_registries()
    registry_unavailable = registries is None
    if area_q and registries is None:
        return (
            "无法按区域过滤：读取 Home Assistant 区域/设备注册表失败"
            "（令牌可能权限不足，或 WebSocket 不可用）；可改用 domain/query。"
        )
    registry_map = registries or {}
    area_names: set[str] | None = None
    area_note = ""
    if area_q:
        area_names, area_note, available_areas = _resolve_area_names(
            area_q, registry_map
        )
        if not area_names:
            body = (
                f"共 {total} 个实体，当前范围返回 {scope_count} 个（{scope}）；"
                "匹配 0 个，本次显示 0 个，剩余 0 个。"
                f"\n筛选：{filters_desc}"
                f"\n{_area_not_found_text(area_q, available_areas)}"
            )
            return fence_untrusted("Home Assistant 状态", body, "智能家居设备上报")
    matched = _filter_states(
        scope_states,
        registry_map,
        query=q,
        device_class=dc,
        area_names=area_names,
    )
    matched, dedup_info, dedup_stats = _dedup_states(matched, registry_map)
    ordered = _sort_states(matched, registry_map, q)
    matched_count = len(ordered)

    def header_for(shown: int, remaining: int) -> str:
        header = (
            f"共 {total} 个实体，当前范围返回 {scope_count} 个（{scope}）；"
            f"匹配 {matched_count} 个，本次显示 {shown} 个，剩余 {remaining} 个。"
        )
        if show_filters:
            header += f"\n筛选：{filters_desc}"
        if area_note:
            header += f"\n（{area_note}）"
        if registry_unavailable:
            header += (
                "\n（设备/区域/平台注册表不可用，未做跨平台去重；"
                "仅匹配 entity_id/friendly_name）"
            )
        dedup_line = _dedup_note(dedup_stats)
        if dedup_line:
            header += f"\n{dedup_line}"
        return header

    if not ordered:
        body = header_for(0, 0)
        body += "\n没有匹配的实体；可调整或去掉 query/device_class/area 条件。"
        if q:
            suggestions = _query_suggestions(
                scope_states,
                registry_map,
                q,
                device_class=dc,
                area_names=area_names,
            )
            if suggestions:
                body += "\n可能是你想找：" + "、".join(suggestions)
            domains = sorted(
                {str(st.get("entity_id") or "").split(".", 1)[0] for st in scope_states}
            )
            if domains:
                shown_domains = "、".join(domains[:15])
                suffix = f" 等 {len(domains)} 个" if len(domains) > 15 else ""
                body += f"\n可用 domain：{shown_domains}{suffix}"
        if len(body) > _MAX_OUTPUT_CHARS:
            body = body[: _MAX_OUTPUT_CHARS - 24] + "\n…（内容过长，已截断）"
        return fence_untrusted("Home Assistant 状态", body, "智能家居设备上报")

    page = ordered[offset_val : offset_val + limit_val]
    shown_rows = [
        _format_state_entry(
            st,
            registry_map,
            dedup_info.get(str(st.get("entity_id") or "").lower()),
        )
        for st in page
    ]
    while True:
        shown = len(shown_rows)
        remaining = max(0, matched_count - (offset_val + shown))
        header = header_for(shown, remaining)
        if offset_val >= matched_count:
            footer = (
                f"\n（offset={offset_val} 超出匹配数量 {matched_count}，"
                "请从 offset=0 开始。）"
            )
        elif remaining > 0:
            footer = (
                f"\n…还有 {remaining} 个未显示；可用 query/device_class/area 缩小范围，"
                f"或 offset={offset_val + shown} 继续查看。"
            )
        else:
            footer = ""
        body = header + ("\n" + "\n".join(shown_rows) if shown_rows else "") + footer
        if len(body) <= _MAX_OUTPUT_CHARS or not shown_rows:
            break
        shown_rows.pop()
    if len(body) > _MAX_OUTPUT_CHARS:
        body = body[: _MAX_OUTPUT_CHARS - 24] + "\n…（内容过长，已截断）"
    return fence_untrusted("Home Assistant 状态", body, "智能家居设备上报")


async def ha_capabilities(
    query: str = "",
    domain: str = "",
    device_class: str = "",
    area: str = "",
    limit: int | None = None,
    offset: int | None = None,
    user_id: str = "",
) -> str:
    """列出实体的能力属性与各 domain 的 service/字段（支持筛选分页）。"""
    denied = _denied_text(user_id)
    if denied:
        return denied

    dom = (domain or "").strip().lower()
    q, err = _validate_text(query, "query", _QUERY_MAX_LEN)
    if err:
        return err
    dc, err = _validate_text(device_class, "device_class", _DEVICE_CLASS_MAX_LEN)
    if err:
        return err
    if dc:
        dc = dc.lower()
        if not _DOMAIN_RE.match(dc):
            return "参数错误：device_class 形态不合法（形如 temperature）"
    area_q, err = _validate_text(area, "area", _AREA_MAX_LEN)
    if err:
        return err
    limit_val, err = _parse_int_param(
        limit,
        "limit",
        minimum=1,
        maximum=_MAX_LIMIT,
        default=_DEFAULT_LIMIT,
    )
    if err:
        return err
    offset_val, err = _parse_int_param(
        offset,
        "offset",
        minimum=0,
        maximum=_MAX_OFFSET,
        default=0,
    )
    if err:
        return err
    assert limit_val is not None and offset_val is not None
    if dom:
        err = _validate_domain(dom)
        if err:
            return err

    _, data, err = await _request("GET", "/api/states")
    if err:
        return err
    if not isinstance(data, list):
        return "Home Assistant 返回了意外的数据"
    states = [st for st in data if isinstance(st, dict)]
    if not states:
        return "Home Assistant 当前没有实体状态"
    total = len(states)
    all_domains = sorted(
        {str(st.get("entity_id") or "").split(".", 1)[0] for st in states}
    )
    if dom:
        scope_states = [
            st
            for st in states
            if str(st.get("entity_id") or "").split(".", 1)[0] == dom
        ]
        if not scope_states:
            return (
                f"发现 {total} 个实体，涉及 {len(all_domains)} 个 domain。\n"
                f"Home Assistant 没有 domain 为「{dom}」的实体状态"
            )
    else:
        scope_states = states

    show_filters = bool(q or dc or area_q)
    filters_desc = _filter_desc(dom, q, dc, area_q)
    first_line = f"发现 {total} 个实体，涉及 {len(all_domains)} 个 domain。"

    registries = await _load_registries()
    registry_unavailable = registries is None
    if area_q and registries is None:
        return (
            "无法按区域过滤：读取 Home Assistant 区域/设备注册表失败"
            "（令牌可能权限不足，或 WebSocket 不可用）；可改用 domain/query。"
        )
    registry_map = registries or {}
    area_names: set[str] | None = None
    area_note = ""
    if area_q:
        area_names, area_note, available_areas = _resolve_area_names(
            area_q, registry_map
        )
        if not area_names:
            body = (
                f"{first_line}\n筛选：{filters_desc}；"
                "匹配 0 个，本次显示 0 个，剩余 0 个。"
                f"\n{_area_not_found_text(area_q, available_areas)}"
            )
            return fence_untrusted("Home Assistant 设备能力", body, "智能家居设备上报")
    matched = _filter_states(
        scope_states,
        registry_map,
        query=q,
        device_class=dc,
        area_names=area_names,
    )
    matched, dedup_info, dedup_stats = _dedup_states(matched, registry_map)
    ordered = _sort_states(matched, registry_map, q)
    matched_count = len(ordered)

    if not ordered:
        body = first_line
        body += (
            f"\n筛选：{filters_desc}；匹配 0 个，本次显示 0 个，剩余 0 个。"
            if show_filters
            else f"\n匹配 0 个，本次显示 0 个，剩余 0 个（{_filter_desc(dom, '', '', '')}）。"
        )
        if area_note:
            body += f"\n（{area_note}）"
        if registry_unavailable:
            body += (
                "\n（设备/区域/平台注册表不可用，未做跨平台去重；"
                "仅匹配 entity_id/friendly_name）"
            )
        body += "\n没有匹配的实体；可调整或去掉 query/device_class/area 条件。"
        if q:
            suggestions = _query_suggestions(
                scope_states,
                registry_map,
                q,
                device_class=dc,
                area_names=area_names,
            )
            if suggestions:
                body += "\n可能是你想找：" + "、".join(suggestions)
        if len(body) > _MAX_OUTPUT_CHARS:
            body = body[: _MAX_OUTPUT_CHARS - 24] + "\n…（内容过长，已截断）"
        return fence_untrusted("Home Assistant 设备能力", body, "智能家居设备上报")

    matched_domains = sorted(
        {str(st.get("entity_id") or "").split(".", 1)[0] for st in ordered}
    )
    supported = [d for d in matched_domains if d in _ACTIONS_BY_DOMAIN]
    action_lines: list[str] = []
    for domain_name in matched_domains:
        allowed = _ACTIONS_BY_DOMAIN.get(domain_name, frozenset())
        action_lines.append(
            f"{domain_name} YunBot 可执行："
            + ("、".join(sorted(allowed)) if allowed else "无（仅查询）")
        )

    service_lines: list[str] = []
    # 只为实际出现且受支持的 domain 请求 service，避免 N 个实体 => N 次请求。
    for domain_name in supported:
        _, svcs, err = await _request("GET", f"/api/services/{domain_name}")
        if err:
            service_lines.append(f"{domain_name} service 发现失败：{err}")
            continue
        if not isinstance(svcs, list):
            continue
        names = sorted(
            str(s.get("service") or "")
            for s in svcs
            if isinstance(s, dict) and s.get("service")
        )
        service_lines.append(f"{domain_name} HA service：{'、'.join(names) or '无'}")

    page = ordered[offset_val : offset_val + limit_val]
    entity_lines: list[str] = []
    for st in page:
        attrs = _state_attrs(st)
        cap: list[str] = []
        for key in _CAPABILITY_ATTRS:
            if key == "friendly_name" or key not in attrs:
                continue
            value = attrs[key]
            if isinstance(value, dict | list):
                value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            cap.append(f"{key}={str(value).replace(chr(10), ' ')[:120]}")
        detail = "；" + "，".join(cap) if cap else ""
        entity_lines.append(
            _format_state_entry(
                st,
                registry_map,
                dedup_info.get(str(st.get("entity_id") or "").lower()),
                detail=detail,
                max_len=700,
            )
        )

    def _render_body(shown_count: int, action_count: int, service_count: int) -> str:
        shown = shown_count
        remaining = max(0, matched_count - (offset_val + shown))
        count_line = (
            f"匹配 {matched_count} 个实体，本次显示 {shown} 个，剩余 {remaining} 个"
        )
        if show_filters:
            count_line += f"（筛选：{filters_desc}）"
        elif dom:
            count_line += f"（domain={dom}）"
        count_line += "。"
        fixed_lines = [first_line, count_line]
        if area_note:
            fixed_lines.append(f"（{area_note}）")
        if registry_unavailable:
            fixed_lines.append(
                "（设备/区域/平台注册表不可用，未做跨平台去重；"
                "仅匹配 entity_id/friendly_name）"
            )
        dedup_line = _dedup_note(dedup_stats)
        if dedup_line:
            fixed_lines.append(dedup_line)
        if action_count < len(action_lines):
            omitted_actions = len(action_lines) - action_count
            fixed_lines.extend(action_lines[:action_count])
            fixed_lines.append(
                f"…（其余 {omitted_actions} 个 domain 的可执行动作摘要已省略）"
            )
        else:
            fixed_lines.extend(action_lines)
        if service_count < len(service_lines):
            omitted_services = len(service_lines) - service_count
            fixed_lines.extend(service_lines[:service_count])
            fixed_lines.append(
                f"…（其余 {omitted_services} 个 domain 的 service 清单已省略）"
            )
        else:
            fixed_lines.extend(service_lines)
        if offset_val >= matched_count:
            footer = (
                f"\n…（offset={offset_val} 超出匹配数量 {matched_count}，"
                "请从 offset=0 开始）"
            )
        elif remaining > 0:
            actions_note = (
                "可执行动作摘要已保留；"
                if action_count >= len(action_lines)
                else "可执行动作摘要已优先保留；"
            )
            page_note = (
                f"本页其余 {len(page) - shown} 个实体已省略；"
                if shown < len(page)
                else ""
            )
            footer = (
                f"\n…（能力清单已截断；{page_note}{actions_note}"
                f"匹配 {matched_count} 个，已显示 {shown} 个，剩余 {remaining} 个；"
                f"可用 query/domain 缩小范围，或 offset={offset_val + shown} 继续查看）"
            )
        else:
            footer = ""
        parts = list(fixed_lines)
        if shown > 0:
            parts.append("\n".join(entity_lines[:shown]))
        return "\n".join(parts) + footer

    max_chars = _MAX_OUTPUT_CHARS
    min_entities = 1 if (page and offset_val < matched_count) else 0
    action_count = len(action_lines)
    while (
        action_count > 0
        and len(_render_body(min_entities, action_count, 0)) > max_chars
    ):
        action_count -= 1
    shown_count = 0
    for candidate_count in range(len(entity_lines), -1, -1):
        if len(_render_body(candidate_count, action_count, 0)) <= max_chars:
            shown_count = candidate_count
            break
    if shown_count < min_entities:
        shown_count = min_entities
    service_count = 0
    for candidate_count in range(len(service_lines), -1, -1):
        if len(_render_body(shown_count, action_count, candidate_count)) <= max_chars:
            service_count = candidate_count
            break
    body = _render_body(shown_count, action_count, service_count)
    if len(body) > max_chars:
        lines = body.splitlines()
        while lines and len("\n".join(lines)) > max_chars - 24:
            lines.pop()
        body = "\n".join(lines) + "\n…（内容过长，已截断）"
    return fence_untrusted("Home Assistant 设备能力", body, "智能家居设备上报")


async def ha_history(
    entity_id: str,
    start_time: str = "",
    end_time: str = "",
    user_id: str = "",
) -> str:
    """查询单个实体的详细状态历史（默认最近 24 小时，最多 31 天）。"""
    denied = _denied_text(user_id)
    if denied:
        return denied
    eid = (entity_id or "").strip().lower()
    err = _validate_entity_id(eid)
    if err:
        return err
    start, end, err = _time_bounds(start_time, end_time, _HISTORY_MAX_DAYS)
    if err:
        return err

    start_s = _api_time(start)  # type: ignore[arg-type]
    end_s = _api_time(end)  # type: ignore[arg-type]
    _, data, err = await _request(
        "GET",
        f"/api/history/period/{up.quote(start_s, safe='')}",
        params={
            "filter_entity_id": eid,
            "end_time": end_s,
            "minimal_response": "true",
            "no_attributes": "true",
            "significant_changes_only": "0",
            "skip_initial_state": "true",
        },
    )
    if err:
        return err
    if not isinstance(data, list):
        return "Home Assistant 返回了意外的数据"

    points: list[str] = []
    for group in data:
        if not isinstance(group, list):
            continue
        for st in group:
            if not isinstance(st, dict) or st.get("entity_id") != eid:
                continue
            when = str(st.get("last_changed") or st.get("last_updated") or "?")
            points.append(f"{when} {st.get('state', 'unknown')}")
    if not points:
        return "该时间段没有历史状态（Recorder 可能未启用，或实体已被排除记录）"
    body = f"共 {len(points)} 个状态点：\n" + "\n".join(points)
    if len(body) > _MAX_OUTPUT_CHARS:
        body = body[:_MAX_OUTPUT_CHARS] + "\n…（历史点过多，已截断）"
    return fence_untrusted("Home Assistant 历史状态", body, "智能家居设备上报")


async def ha_logbook(
    entity_id: str,
    start_time: str = "",
    end_time: str = "",
    user_id: str = "",
) -> str:
    """查询单个实体的事件记录（默认最近 24 小时，最多 31 天）。"""
    denied = _denied_text(user_id)
    if denied:
        return denied
    eid = (entity_id or "").strip().lower()
    err = _validate_entity_id(eid)
    if err:
        return err
    start, end, err = _time_bounds(start_time, end_time, _LOGBOOK_MAX_DAYS)
    if err:
        return err

    start_s = _api_time(start)  # type: ignore[arg-type]
    end_s = _api_time(end)  # type: ignore[arg-type]
    _, data, err = await _request(
        "GET",
        f"/api/logbook/{up.quote(start_s, safe='')}",
        params={"entity": eid, "end_time": end_s},
    )
    if err:
        return err
    if not isinstance(data, list):
        return "Home Assistant 返回了意外的数据"

    lines: list[str] = []
    for event in data:
        if not isinstance(event, dict):
            continue
        when = str(event.get("when") or "?")
        what = str(event.get("what") or "unknown").replace("\n", " ")[:160]
        lines.append(f"{when} {what}")
    if not lines:
        return "该时间段没有事件记录"
    body = f"共 {len(lines)} 条事件：\n" + "\n".join(lines)
    if len(body) > _MAX_OUTPUT_CHARS:
        body = body[:_MAX_OUTPUT_CHARS] + "\n…（事件过多，已截断）"
    return fence_untrusted("Home Assistant 事件记录", body, "智能家居设备上报")


async def ha_statistics(
    entity_id: str,
    start_time: str = "",
    end_time: str = "",
    interval: str = "hourly",
    user_id: str = "",
) -> str:
    """查询单个实体的长期统计（默认最近 24 小时，最多 366 天）。"""
    denied = _denied_text(user_id)
    if denied:
        return denied
    eid = (entity_id or "").strip().lower()
    err = _validate_entity_id(eid)
    if err:
        return err
    interval = (interval or "hourly").strip().lower()
    if interval not in {"hourly", "daily", "monthly"}:
        return "参数错误：interval 仅支持 hourly / daily / monthly"
    start, end, err = _time_bounds(start_time, end_time, _STATISTICS_MAX_DAYS)
    if err:
        return err

    metadata, err = await _ws_call(
        "recorder/get_statistics_metadata", {"statistic_ids": [eid]}
    )
    if err:
        return err
    statistic_ids = (
        [
            str(item["statistic_id"])
            for item in metadata
            if isinstance(item, dict) and item.get("statistic_id")
        ]
        if isinstance(metadata, list)
        else []
    )
    if not statistic_ids:
        return "该实体没有长期统计（需要 Recorder 记录，且实体不能排除在统计之外）"

    period = {"hourly": "hour", "daily": "day", "monthly": "month"}[interval]
    result, err = await _ws_call(
        "recorder/statistics_during_period",
        {
            "start_time": _api_time(start),  # type: ignore[arg-type]
            "end_time": _api_time(end),  # type: ignore[arg-type]
            "statistic_ids": statistic_ids,
            "period": period,
            "types": ["state", "sum", "mean", "min", "max", "change"],
        },
    )
    if err:
        return err
    if not isinstance(result, dict):
        return "Home Assistant 返回了意外的统计数据"

    lines: list[str] = []
    for rows in result.values():
        if not isinstance(rows, list):
            continue
        for row in rows:
            if not isinstance(row, dict):
                continue
            when = str(row.get("start") or "?")
            parts = [when]
            for label in ("state", "sum", "mean", "min", "max", "change"):
                value = row.get(label)
                if value is not None:
                    parts.append(f"{label}={value}")
            lines.append(" ".join(str(p) for p in parts))
    if not lines:
        return "该实体没有长期统计（需要 Recorder 记录，且实体不能排除在统计之外）"
    body = f"共 {len(lines)} 个统计点（interval={interval}）：\n" + "\n".join(lines)
    if len(body) > _MAX_OUTPUT_CHARS:
        body = body[:_MAX_OUTPUT_CHARS] + "\n…（统计点过多，已截断）"
    return fence_untrusted("Home Assistant 长期统计", body, "智能家居设备上报")


def _prune_pending(now: float) -> None:
    for key in [k for k, v in _PENDING.items() if now - v["ts"] > _CONFIRM_TTL]:
        _PENDING.pop(key, None)


def _canonical_payload(payload: dict) -> str:
    return json.dumps(
        payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False
    )


def _payload(
    domain: str, action: str, value: str, data: dict | None
) -> tuple[dict | None, str]:
    raw = (value or "").strip()
    if raw and data:
        return None, "参数错误：value 与 data 只能二选一"
    if raw:
        if action == "set_temperature":
            try:
                temp = float(raw)
            except ValueError:
                return None, "参数错误：value 必须是数字（°C）"
            if not 5.0 <= temp <= 35.0:
                return None, "参数错误：温度需在 5~35°C"
            return {"temperature": temp}, ""
        if action == "turn_on" and domain == "light":
            try:
                pct = int(raw)
            except ValueError:
                return None, "参数错误：亮度需为 1~100 的整数"
            if not 1 <= pct <= 100:
                return None, "参数错误：亮度需为 1~100"
            return {"brightness_pct": pct}, ""
        return None, (
            f"参数错误：{domain}.{action} 不接受 value"
            "（请用 data 传枚举参数，或仅用于 light 亮度 / climate 温度）"
        )

    if not data:
        return {}, ""
    if not isinstance(data, dict):
        return None, "参数错误：data 必须是对象"
    if len(data) > 8:
        return None, "参数错误：data 最多允许 8 个字段"
    allowed = _ACTION_FIELDS.get((domain, action), {})
    unknown = sorted(set(data) - set(allowed))
    if unknown:
        return None, f"参数错误：{domain}.{action} 不支持字段 {', '.join(unknown)}"

    payload: dict = {}
    for key, spec in allowed.items():
        if key not in data:
            continue
        val = data[key]
        kind = spec["kind"]
        if kind == "boolean":
            if not isinstance(val, bool):
                return None, f"参数错误：{key} 必须是布尔值"
            payload[key] = val
        elif kind == "string":
            if not isinstance(val, str) or not val.strip():
                return None, f"参数错误：{key} 必须是非空字符串"
            val = val.strip()
            if len(val) > spec["max_len"]:
                return None, f"参数错误：{key} 过长"
            choices = spec.get("choices")
            if choices and val not in choices:
                return None, f"参数错误：{key} 仅支持 {', '.join(choices)}"
            payload[key] = val
        else:
            if isinstance(val, bool):
                return None, f"参数错误：{key} 必须是数字"
            try:
                num = float(val)
            except (TypeError, ValueError):
                return None, f"参数错误：{key} 必须是数字"
            if not math.isfinite(num) or not spec["min"] <= num <= spec["max"]:
                return None, f"参数错误：{key} 需在 {spec['min']}~{spec['max']} 之间"
            if spec["integer"] and not num.is_integer():
                return None, f"参数错误：{key} 必须是整数"
            payload[key] = int(num) if spec["integer"] else num
    return payload, ""


async def ha_control(
    entity_id: str,
    action: str,
    value: str = "",
    data: dict | None = None,
    token: str = "",
    user_id: str = "",
) -> str:
    """对实体执行枚举动作；敏感域需 token 二次确认。"""
    denied = _denied_text(user_id)
    if denied:
        logger.warning("ha_control denied: user=%r reason=superuser", user_id)
        return denied
    if not at_least("medium"):
        logger.warning("ha_control denied: user=%r reason=permission_level", user_id)
        return (
            "当前权限级别不允许设备控制（需要 AGENT_PERMISSION_LEVEL=medium 或 high）。"
        )

    eid = (entity_id or "").strip().lower()
    act = (action or "").strip().lower()
    err = _validate_entity_id(eid)
    if err:
        logger.warning("ha_control rejected: user=%r reason=entity_id", user_id)
        return err
    domain = eid.split(".", 1)[0]
    allowed = _ACTIONS_BY_DOMAIN.get(domain)
    if not allowed:
        logger.warning(
            "ha_control rejected: user=%r domain=%r reason=unsupported_domain",
            user_id,
            domain,
        )
        return f"拒绝：不支持控制 domain「{domain}」"
    if act not in allowed:
        logger.warning(
            "ha_control rejected: user=%r domain=%r action=%r reason=unsupported_action",
            user_id,
            domain,
            act,
        )
        return f"拒绝：{domain} 不支持动作「{act}」；可选：{'、'.join(sorted(allowed))}"

    body_data, err = _payload(domain, act, value, data)
    if err:
        logger.warning(
            "ha_control rejected: user=%r domain=%r action=%r reason=payload",
            user_id,
            domain,
            act,
        )
        return err
    assert body_data is not None
    canonical = _canonical_payload(body_data)

    if domain in _SENSITIVE_DOMAINS:
        now = time.monotonic()
        _prune_pending(now)
        key = (user_id or "-", eid, act, canonical)
        if not token:
            new_token = secrets.token_hex(4)
            _PENDING[key] = {"token": new_token, "ts": now}
            detail = f"（data={canonical}）" if canonical != "{}" else ""
            logger.info(
                "ha_control challenge issued: user=%r entity=%s action=%s",
                user_id,
                eid,
                act,
            )
            return (
                f"确认：将对 {eid} 执行 {domain}.{act}{detail}\n"
                f"确认码 {new_token}（{_CONFIRM_TTL} 秒内有效）。"
                "确认无误后带上该确认码、参数完全一致地二次调用本工具即可执行；"
                "不确认则什么都不做。"
            )
        pending = _PENDING.get(key)
        if pending is None or not secrets.compare_digest(pending["token"], token):
            _PENDING.pop(key, None)
            logger.warning(
                "ha_control challenge rejected: user=%r entity=%s action=%s",
                user_id,
                eid,
                act,
            )
            return "错误：确认码不正确或已过期——请重新发起（不带 token 调用一次）"
        _PENDING.pop(key, None)
        logger.info(
            "ha_control challenge consumed: user=%r entity=%s action=%s",
            user_id,
            eid,
            act,
        )

    status, response, err = await _request(
        "POST",
        f"/api/services/{domain}/{act}",
        {**body_data, "entity_id": eid},
    )
    # HA service 正常回包应含 JSON；204/空 200 无法确认设备是否实际执行。
    if not err and 200 <= status < 300 and response is None:
        err = "Home Assistant 返回空响应"
    if err:
        uncertain = _control_error_is_uncertain(status, err)
        logger.log(
            logging.WARNING if uncertain else logging.INFO,
            "ha_control request failed: user=%r entity=%s action=%s "
            "status=%s uncertain=%s",
            user_id,
            eid,
            act,
            status,
            uncertain,
        )
        if uncertain:
            return (
                "uncertain: 设备控制结果不确定（"
                + err
                + "）；本轮不要重试，请先用文字说明情况。"
            )
        return err
    logger.info("ha_control: user=%s entity=%s action=%s", user_id, eid, act)

    lines = [f"已执行 {domain}.{act} → {eid}"]
    if isinstance(response, list):
        for st in response[:5]:
            if isinstance(st, dict) and st.get("entity_id"):
                lines.append(_format_state(st))
    body = "\n".join(lines)[:_MAX_OUTPUT_CHARS]
    return fence_untrusted("Home Assistant 执行结果", body, "智能家居设备上报")


def _action_description() -> str:
    parts: list[str] = []
    for (domain, action), fields in sorted(_ACTION_FIELDS.items()):
        names: list[str] = []
        for name, spec in fields.items():
            if spec["kind"] == "boolean":
                names.append(name)
            elif spec["kind"] == "string":
                if spec.get("choices"):
                    names.append(f"{name}({'/'.join(spec['choices'])})")
                else:
                    names.append(name)
            else:
                suffix = " 整数" if spec["integer"] else ""
                names.append(f"{name}({spec['min']}~{spec['max']}{suffix})")
        parts.append(
            f"{domain}.{action}" + (f" data={{{', '.join(names)}}}" if names else "")
        )
    return "；".join(parts)


_STATE_DESCRIPTION = (
    "查询 Home Assistant 实体状态（仅管理员）。"
    "给了 entity_id 则只查那一个；否则可按 domain、query（不区分大小写匹配 "
    "entity_id/friendly_name/设备名/区域名/别名，支持分词与拼写容错）、"
    "device_class、area（支持区域名近似匹配）、limit/offset 过滤分页，"
    "结果附带设备/区域/隐藏标记；隐藏实体排后。"
    "列表/查询会按物理设备与能力合并跨集成平台重复实体，"
    "按 AGENT_HA_PLATFORM_PRIORITY 选首选并标注另一平台来源/数值差异；"
    "精确 entity_id 查询不去重。"
    "无任何筛选参数时只返回各 domain 数量与示例摘要，"
    "避免倒出上百条状态；查明细请传 query 或筛选/分页参数。"
    "无匹配时会给候选实体与可用 domain。"
    "历史曲线用 ha_history，设备能力用 ha_capabilities。"
)

_CAPABILITIES_DESCRIPTION = (
    "列出 Home Assistant 实体的能力属性，以及各 domain 的 "
    "HA service 与 YunBot 实际可执行动作（仅管理员，只读）。"
    "支持 domain、query（分词/拼写容错/别名匹配）、device_class、"
    "area（区域近似匹配）过滤与 limit/offset 分页；"
    "列表会按物理设备与能力合并跨集成平台重复实体并标注来源差异；"
    "可执行动作摘要始终在最前面。"
)

_HISTORY_DESCRIPTION = (
    "查询单个实体的详细状态历史曲线（仅管理员，只读）。"
    "时间需含时区的 ISO 8601；默认最近 24 小时，最多 31 天。"
    "Recorder 默认详细历史约保留 10 天，被排除记录的实体没有数据。"
)

_LOGBOOK_DESCRIPTION = (
    "查询单个实体的事件/操作记录（仅管理员，只读）。"
    "时间需含时区的 ISO 8601；默认最近 24 小时，最多 31 天。"
)

_STATISTICS_DESCRIPTION = (
    "查询单个实体的长期统计（仅管理员，只读，走 HA WebSocket recorder）。"
    "时间需含时区的 ISO 8601；默认最近 24 小时，最多 366 天；"
    "interval 仅支持 hourly/daily/monthly。需要 Recorder 且实体未被排除统计。"
)

_CONTROL_DESCRIPTION = (
    "控制 Home Assistant 设备（仅管理员，medium+）。"
    "entity_id 形态须为 domain.object_id，动作与参数按 domain/action 固定："
    + _action_description()
    + "。没有任意 service 调用面。lock/cover/alarm_control_panel/climate/scene "
    "需两段确认：先不带 token 调用拿到确认码，再带 token 且参数完全一致地"
    "二次调用才执行。"
)


def register_homeassistant_skills(registry: SkillRegistry) -> list[str]:
    """注册 HA 技能；未配置 base_url/token 时整体关闭。"""
    if not _configured():
        return []
    names = ["ha_state", "ha_capabilities", "ha_history", "ha_logbook", "ha_statistics"]

    @registry.register(
        "ha_state",
        _STATE_DESCRIPTION,
        {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "要查询的实体，如 light.living_room；省略则筛选或返回摘要",
                },
                "domain": {
                    "type": "string",
                    "description": "按 domain 过滤，如 light；与 entity_id 二选一",
                },
                "query": {
                    "type": "string",
                    "description": "不区分大小写匹配 entity_id / friendly_name / 设备名 / 区域名 / 别名，支持分词与拼写容错",
                },
                "device_class": {
                    "type": "string",
                    "description": "按 state 的 device_class 过滤，如 temperature",
                },
                "area": {
                    "type": "string",
                    "description": "按 HA 区域名过滤，支持近似匹配（需 WebSocket 注册表权限）",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MAX_LIMIT,
                    "description": "本次最多显示的实体数，默认 20",
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": _MAX_OFFSET,
                    "description": "分页偏移，默认 0",
                },
            },
        },
        permission="superuser",
    )
    async def ha_state_skill(
        entity_id: str = "",
        domain: str = "",
        query: str = "",
        device_class: str = "",
        area: str = "",
        limit: int | None = None,
        offset: int | None = None,
        user_id: str = "",
    ) -> str:
        return await ha_state(
            entity_id=entity_id,
            domain=domain,
            query=query,
            device_class=device_class,
            area=area,
            limit=limit,
            offset=offset,
            user_id=user_id,
        )

    @registry.register(
        "ha_capabilities",
        _CAPABILITIES_DESCRIPTION,
        {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "不区分大小写匹配 entity_id / friendly_name / 设备名 / 区域名 / 别名，支持分词与拼写容错",
                },
                "domain": {
                    "type": "string",
                    "description": "按 domain 过滤，如 light",
                },
                "device_class": {
                    "type": "string",
                    "description": "按 state 的 device_class 过滤，如 temperature",
                },
                "area": {
                    "type": "string",
                    "description": "按 HA 区域名过滤，支持近似匹配（需 WebSocket 注册表权限）",
                },
                "limit": {
                    "type": "integer",
                    "minimum": 1,
                    "maximum": _MAX_LIMIT,
                    "description": "本次最多显示的实体数，默认 20",
                },
                "offset": {
                    "type": "integer",
                    "minimum": 0,
                    "maximum": _MAX_OFFSET,
                    "description": "分页偏移，默认 0",
                },
            },
        },
        permission="superuser",
    )
    async def ha_capabilities_skill(
        query: str = "",
        domain: str = "",
        device_class: str = "",
        area: str = "",
        limit: int | None = None,
        offset: int | None = None,
        user_id: str = "",
    ) -> str:
        return await ha_capabilities(
            query=query,
            domain=domain,
            device_class=device_class,
            area=area,
            limit=limit,
            offset=offset,
            user_id=user_id,
        )

    @registry.register(
        "ha_history",
        _HISTORY_DESCRIPTION,
        {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "实体 ID，如 sensor.living_temp",
                },
                "start_time": {
                    "type": "string",
                    "description": "含时区的 ISO 8601 开始时间；省略为结束前 24 小时",
                },
                "end_time": {
                    "type": "string",
                    "description": "含时区的 ISO 8601 结束时间；省略为当前时间",
                },
            },
            "required": ["entity_id"],
        },
        permission="superuser",
    )
    async def ha_history_skill(
        entity_id: str,
        start_time: str = "",
        end_time: str = "",
        user_id: str = "",
    ) -> str:
        return await ha_history(
            entity_id=entity_id,
            start_time=start_time,
            end_time=end_time,
            user_id=user_id,
        )

    @registry.register(
        "ha_logbook",
        _LOGBOOK_DESCRIPTION,
        {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "实体 ID，如 lock.front_door",
                },
                "start_time": {
                    "type": "string",
                    "description": "含时区的 ISO 8601 开始时间；省略为结束前 24 小时",
                },
                "end_time": {
                    "type": "string",
                    "description": "含时区的 ISO 8601 结束时间；省略为当前时间",
                },
            },
            "required": ["entity_id"],
        },
        permission="superuser",
    )
    async def ha_logbook_skill(
        entity_id: str,
        start_time: str = "",
        end_time: str = "",
        user_id: str = "",
    ) -> str:
        return await ha_logbook(
            entity_id=entity_id,
            start_time=start_time,
            end_time=end_time,
            user_id=user_id,
        )

    @registry.register(
        "ha_statistics",
        _STATISTICS_DESCRIPTION,
        {
            "type": "object",
            "properties": {
                "entity_id": {
                    "type": "string",
                    "description": "实体 ID，如 sensor.energy_total",
                },
                "start_time": {
                    "type": "string",
                    "description": "含时区的 ISO 8601 开始时间；省略为结束前 24 小时",
                },
                "end_time": {
                    "type": "string",
                    "description": "含时区的 ISO 8601 结束时间；省略为当前时间",
                },
                "interval": {
                    "type": "string",
                    "enum": ["hourly", "daily", "monthly"],
                    "description": "统计粒度，默认 hourly",
                },
            },
            "required": ["entity_id"],
        },
        permission="superuser",
    )
    async def ha_statistics_skill(
        entity_id: str,
        start_time: str = "",
        end_time: str = "",
        interval: str = "hourly",
        user_id: str = "",
    ) -> str:
        return await ha_statistics(
            entity_id=entity_id,
            start_time=start_time,
            end_time=end_time,
            interval=interval,
            user_id=user_id,
        )

    if at_least("medium"):

        @registry.register(
            "ha_control",
            _CONTROL_DESCRIPTION,
            {
                "type": "object",
                "properties": {
                    "entity_id": {
                        "type": "string",
                        "description": "实体 ID，如 light.living_room",
                    },
                    "action": {
                        "type": "string",
                        "description": "动作名（按 domain 枚举，见工具描述）",
                    },
                    "value": {
                        "type": "string",
                        "description": "兼容参数：仅 light.turn_on 亮度 1~100 / "
                        "climate.set_temperature 温度 5~35°C；其余用 data",
                    },
                    "data": {
                        "type": "object",
                        "description": "动作参数对象，字段由 domain/action 决定，见工具描述",
                        "additionalProperties": False,
                    },
                    "token": {
                        "type": "string",
                        "description": "敏感域第二次调用时填第一次返回的确认码",
                    },
                },
                "required": ["entity_id", "action"],
            },
            permission="superuser",
        )
        async def ha_control_skill(
            entity_id: str,
            action: str,
            value: str = "",
            data: dict | None = None,
            token: str = "",
            user_id: str = "",
        ) -> str:
            return await ha_control(
                entity_id=entity_id,
                action=action,
                value=value,
                data=data,
                token=token,
                user_id=user_id,
            )

        names.append("ha_control")

    return names
