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
import json
import logging
import math
import os
import re
import secrets
import time
import urllib.parse as up
from datetime import UTC, datetime, timedelta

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
_CONFIRM_TTL = 120
_HISTORY_MAX_DAYS = 31
_LOGBOOK_MAX_DAYS = 31
_STATISTICS_MAX_DAYS = 366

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
    return httpx.AsyncClient(timeout=_TIMEOUT, follow_redirects=False)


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


async def ha_state(entity_id: str = "", domain: str = "", user_id: str = "") -> str:
    """查询实体当前状态；可用 domain 过滤，不传则列出全部实体。"""
    denied = _denied_text(user_id)
    if denied:
        return denied

    eid = (entity_id or "").strip().lower()
    dom = (domain or "").strip().lower()
    if eid and dom:
        return "参数错误：entity_id 与 domain 只能二选一"
    if eid:
        err = _validate_entity_id(eid)
        if err:
            return err
        _, data, err = await _request("GET", f"/api/states/{eid}")
        if err:
            return err
        if not isinstance(data, dict):
            return "Home Assistant 返回了意外的数据"
        body = _format_state(data)
    else:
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
        if dom:
            states = [
                st
                for st in states
                if str(st.get("entity_id") or "").split(".", 1)[0] == dom
            ]
        rows = [_format_state(st) for st in states]
        if not rows:
            return (
                f"Home Assistant 没有 domain 为「{dom}」的实体状态"
                if dom
                else "Home Assistant 当前没有实体状态"
            )
        scope = f"domain={dom}" if dom else "全部 domain"
        body = (
            f"共 {len(data)} 个实体，当前范围返回 {len(rows)} 个（{scope}）：\n"
            + "\n".join(sorted(rows))
        )

    if len(body) > _MAX_OUTPUT_CHARS:
        body = body[: _MAX_OUTPUT_CHARS - 32] + "\n…（状态过长，已截断）"
    return fence_untrusted("Home Assistant 状态", body, "智能家居设备上报")


async def ha_capabilities(user_id: str = "") -> str:
    """列出全部实体的能力属性，以及各 domain 的 service/字段（只读发现面）。"""
    denied = _denied_text(user_id)
    if denied:
        return denied

    _, data, err = await _request("GET", "/api/states")
    if err:
        return err
    if not isinstance(data, list):
        return "Home Assistant 返回了意外的数据"
    states = [st for st in data if isinstance(st, dict)]
    if not states:
        return "Home Assistant 当前没有实体状态"

    domains = sorted({str(st.get("entity_id") or "").split(".", 1)[0] for st in states})
    supported = [domain for domain in domains if domain in _ACTIONS_BY_DOMAIN]

    # 可执行动作摘要在最前面，避免实体明细把安全边界截断掉。
    summary: list[str] = [f"发现 {len(states)} 个实体，涉及 {len(domains)} 个 domain。"]
    for domain in domains:
        allowed = _ACTIONS_BY_DOMAIN.get(domain, frozenset())
        summary.append(
            f"{domain} YunBot 可执行："
            + ("、".join(sorted(allowed)) if allowed else "无（仅查询）")
        )
    summary_body = "\n".join(summary)
    truncated = len(summary_body) > _MAX_OUTPUT_CHARS - 128
    if truncated:
        summary_body = (
            summary_body[: _MAX_OUTPUT_CHARS - 160] + "\n…（domain 摘要过长，已截断）"
        )

    detail: list[str] = []
    # 只为实际出现且受支持的 domain 请求 service，避免 N 个实体 => N 次请求。
    for domain in supported:
        _, svcs, err = await _request("GET", f"/api/services/{domain}")
        if err:
            detail.append(f"{domain} service 发现失败：{err}")
            continue
        if not isinstance(svcs, list):
            continue
        names = sorted(
            str(s.get("service") or "")
            for s in svcs
            if isinstance(s, dict) and s.get("service")
        )
        detail.append(f"{domain} HA service：{'、'.join(names) or '无'}")

    for st in sorted(states, key=lambda x: str(x.get("entity_id"))):
        attrs = st.get("attributes")
        if not isinstance(attrs, dict):
            attrs = {}
        cap = []
        for key in _CAPABILITY_ATTRS:
            if key == "friendly_name" or key not in attrs:
                continue
            value = attrs[key]
            if isinstance(value, dict | list):
                value = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
            cap.append(f"{key}={str(value).replace(chr(10), ' ')[:120]}")
        detail.append(_format_state(st) + ("；" + "，".join(cap) if cap else ""))

    body = summary_body
    for line in detail:
        if len(body) + 1 + len(line) > _MAX_OUTPUT_CHARS - 64:
            truncated = True
            break
        body += "\n" + line
    if truncated:
        body += "\n…（能力清单过长，已截断；可执行动作摘要已保留）"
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
    "不给 entity_id 时返回全部实体的当前状态，可用 domain 过滤；"
    "给了 entity_id 则只查那一个。历史曲线用 ha_history，设备能力用 ha_capabilities。"
)

_CAPABILITIES_DESCRIPTION = (
    "列出 Home Assistant 全部实体的能力属性，以及各 domain 的 "
    "HA service 与 YunBot 实际可执行动作（仅管理员，只读）。"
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
                    "description": "要查询的实体，如 light.living_room；省略则列出实体",
                },
                "domain": {
                    "type": "string",
                    "description": "按 domain 过滤，如 light；与 entity_id 二选一",
                },
            },
        },
        permission="superuser",
    )
    async def ha_state_skill(
        entity_id: str = "", domain: str = "", user_id: str = ""
    ) -> str:
        return await ha_state(entity_id=entity_id, domain=domain, user_id=user_id)

    @registry.register(
        "ha_capabilities",
        _CAPABILITIES_DESCRIPTION,
        {"type": "object", "properties": {}},
        permission="superuser",
    )
    async def ha_capabilities_skill(user_id: str = "") -> str:
        return await ha_capabilities(user_id=user_id)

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
