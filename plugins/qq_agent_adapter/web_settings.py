"""Read-only settings assembly and write validation helpers."""

from __future__ import annotations

import os
import time
from collections.abc import Callable
from typing import Any

from agentcore.boolenv import env_flag
from plugins.qq_agent_adapter import config_write as cw
from plugins.qq_agent_adapter.web_common import (
    _boot_config,
    _env_value_or_none,
    _write_enabled,
    logger,
)

_AGENT_CFG_KEYS = (
    "max_iterations",
    "extract_facts",
    "memory_facts_top_k",
    "memory_facts_threshold",
    "summary_enabled",
    "history_token_budget",
    "summary_max_tokens",
    "summary_fetch_limit",
    "summary_max_chars",
    "history_stale_after",
    "history_max_age_hours",
)

_ARCHIVE_KEYS = ("dir", "keep_days")

_BACKUP_KEYS = ("dir", "keep", "cron", "mirror_dir")


def _memory_summary_from(cfg: dict) -> dict:
    """agent: 段 → 设置视图块。独立成纯函数：白名单纪律不依赖 driver 可单测。"""
    return {"effective": "boot", **{k: cfg.get(k) for k in _AGENT_CFG_KEYS}}


LEGACY_MODEL_KEYS = {
    "LLM_MODEL",
    "LLM_MODELS",
    "LLM_FALLBACK_MODEL",
    "LLM_FALLBACK_BASE_URL",
    "LLM_FALLBACK_API_KEY",
}


def _has_providers() -> bool:
    try:
        from agentcore.skills.registry import get_shared_llm_client

        return get_shared_llm_client().has_providers()
    except Exception:
        return False


def _env_settings_payload(settings_rev: Callable[[str], str]) -> dict:
    """全部 .env 设置项（schema 驱动设置页的数据源）。

    P3 起**全部键都出**（含凭据/URL 类）：凭据只回键名、说明与 ``is_set``，
    ``value`` 与 ``default`` 一律不回——默认值里也可能带口令（DATABASE_URL
    的默认 DSN），回显它等于换一条泄漏路径。``live`` 决定页面标"即时"还是
    "重启生效"，``risk``/``warning`` 供写入前的确认弹窗展示影响说明。
    """
    from .settings_spec import ENV_SPECS, OPTIONS

    groups: dict[str, list[dict]] = {}
    secret_count = 0
    providers_active = _has_providers()
    env_block = cw.env_write_block_reason()
    env_writable = env_block is None
    for s in ENV_SPECS:
        if s.secret:
            secret_count += 1
        raw = os.getenv(s.key)
        item: dict[str, Any] = {
            "key": s.key,
            "kind": s.kind,
            "group": s.group,
            "label": s.label or s.key,
            "description": s.description,
            "default": "" if s.secret else s.default,
            # live 只是生效时机；可写与否还取决于 .env 是否存在（只读模式）
            "live": s.live,
            "writable": s.writable and env_writable,
            "env_writable": env_writable,
            "scope": "env",
            "secret": s.secret,
            "risk": s.risk,
            "warning": s.warning,
            "min": s.min_value,
            "max": s.max_value,
            "max_items": s.max_items,
            "item_max_len": s.item_max_len,
            "max_len": s.max_len,
            "cluster": s.cluster,
            "options": list(OPTIONS.get(s.key, ())),
            "legacy": providers_active and s.key in LEGACY_MODEL_KEYS,
            # P5 乐观锁：前端编辑时带回，写入前比对落盘值
            "rev": settings_rev(s.key),
            # 「清除此值」入口是否提供（写空字符串）；自锁类键不给
            "can_clear": cw.can_clear(s),
        }
        if s.secret:
            item["value"] = None
        else:
            # provider 模式下 legacy 模型键的值可能内嵌 endpoint，不回显；
            # LLM_MODEL 的 ``模型[@端点]`` 同样隐藏端点（L03，URL 类不回显）
            if item.get("legacy"):
                item["value"] = None
            elif s.key == "LLM_MODEL" and raw is not None:
                item["value"] = cw.redact_model_spec(raw)
            else:
                item["value"] = raw
        item["is_set"] = bool(raw)
        groups.setdefault(s.group, []).append(item)
    return {
        "total": len(ENV_SPECS),
        "secret_count": secret_count,
        "writable": sum(1 for s in ENV_SPECS if s.writable and env_writable),
        "env_writable": env_writable,
        "env_reason": env_block,
        "groups": [{"name": name, "items": items} for name, items in groups.items()],
    }


def _tts_settings_payload() -> dict:
    """语音页的安全状态摘要；端点与凭据不离开服务端。"""
    from agentcore.music.silk import silk_available
    from agentcore.tts.config import load_config

    cfg = load_config()
    silk_ready, silk_reason = silk_available()
    return {
        # 开关改变注册面，需要重启；其余限额在技能已注册时实时读取
        "effective": "boot",
        "enabled": cfg.enabled,
        "voice_probability": cfg.voice_probability,
        "provider_ready": cfg.provider_ready,
        "silk_ready": silk_ready,
        "silk_reason": "" if silk_ready else silk_reason,
        "model": cfg.model,
        "voice": cfg.voice,
        "allowed_group_count": len(cfg.allowed_groups),
        "max_chars": cfg.max_chars,
    }


def _search_providers_admin() -> tuple[list, bool]:
    """搜索源列表 + 降级标记（admin_view：含完整 endpoint，不含 key）。

    优先 search-providers.json（多源），缺失回落 env 单配置；**损坏**返回空
    列表 + degraded=True——运行态已回落 env 单源（M9：旧实现面板显示空、
    管理员无从知道实际在跑 env 回落源）。与 llm provider_status() 同口径：
    完整 endpoint 只在鉴权 web 面出现。
    """
    from agentcore.skills import search as _s
    from agentcore.skills import search_providers as sp

    try:
        return [p.admin_view() for p in sp.load().providers], False
    except FileNotFoundError:
        return [p.admin_view() for p in _s._env_single_provider()], False
    except sp.SearchProviderConfigError:
        logger.warning(
            "search-providers.json 损坏：面板标记降级（运行态回落 env 单源）"
        )
        return [], True


async def _search_probe_detail(provider) -> str:
    """探测搜索源连通性：发一个最小查询（max_results=1），失败返回原因。"""
    import httpx

    from agentcore.skills import search as _s

    try:
        client = _s.get_search_client().client
        await _s._search_items_one(provider, client, "test", 1, "zh-CN")
        return ""
    except httpx.HTTPStatusError as e:
        # 服务端回了状态码（401 鉴权 / 402 配额 / 404 端点...）：只回状态码。
        # 不回显上游响应体——其中可能含内部错误细节/回显请求（REVIEW-1b16fa7..
        # 9c2d3c1 M5：与 llm 侧 provider_probe_detail 的既定决策同口径；
        # 搜索 endpoint 完全 web 可配，回显体即半盲 SSRF 读原语）。
        return f"探测失败：HTTP {e.response.status_code}"
    except Exception as e:
        # 只回类型名：str(e) 可能含自配端点 URL（内网 host 名）
        return f"探测失败：{type(e).__name__}"


def _yaml_settings_payload(settings_rev: Callable[[str], str]) -> dict:
    """config.yaml 的可编辑标量项（列表类如 push.jobs 只展示、不可写）。"""
    from .config_yaml import YAML_OPTIONS, YAML_SPECS, config_path

    path = config_path()
    out: dict[str, Any] = {
        "path": str(path),
        "total": len(YAML_SPECS),
        "writable": sum(1 for s in YAML_SPECS if s.writable),
        "groups": [],
        "error": None,
    }
    try:
        import yaml

        data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    except Exception as e:
        out["error"] = type(e).__name__
        return out

    def _get(dotted: str):
        cur = data
        for part in dotted.split("."):
            if not isinstance(cur, dict) or part not in cur:
                return None
            cur = cur[part]
        return cur

    groups: dict[str, list[dict]] = {}
    for s in YAML_SPECS:
        groups.setdefault(s.group, []).append(
            {
                "key": "yaml:" + s.path,
                "path": s.path,
                "scope": "yaml",
                "kind": s.kind,
                "group": s.group,
                "label": s.label,
                "description": s.description,
                "default": s.default,
                "live": s.live,
                "writable": s.writable,
                "secret": False,
                "risk": s.risk,
                "warning": s.warning,
                "can_clear": False,
                "min": s.min_value,
                "max": s.max_value,
                "max_len": s.max_len,
                "cluster": s.cluster,
                "options": list(YAML_OPTIONS.get(s.path, ())),
                "value": _get(s.path),
                "is_set": _get(s.path) is not None,
                # P5 乐观锁：与 .env 侧同口径
                "rev": settings_rev("yaml:" + s.path),
            }
        )
    out["groups"] = [{"name": n, "items": i} for n, i in groups.items()]
    return out


def _gate_value(gate_key: str | None):
    """从**文件**读簇开关（env 或 yaml）；缺失时回落进程 env / Schema 默认。

    必须读文件而不是 ``os.environ``：boot 键改了之后进程里还是旧值，
    只信 env 会让"已存盘待重启的关闭状态"被绕过。
    """
    if not gate_key:
        return None
    if gate_key.startswith("yaml:"):
        from .config_yaml import config_path

        try:
            import yaml

            data = yaml.safe_load(config_path().read_text(encoding="utf-8")) or {}
            cur = data
            for part in gate_key[5:].split("."):
                cur = cur[part]
            return bool(cur)
        except Exception:
            return None
    from .config_write import env_file_path, parse_env_value, read_env_text

    raw = None
    try:
        raw = parse_env_value(read_env_text(env_file_path()), gate_key)
    except Exception:
        raw = None
    if raw is None:
        raw = os.getenv(gate_key)
    if raw is None:
        from .settings_spec import ENV_SPECS

        spec = next((x for x in ENV_SPECS if x.key == gate_key), None)
        raw = spec.default if spec is not None else "1"
    # G（REVIEW 2026-11-02）：走 boolenv——旧手解把脏值静默按**开**处理
    # （配了 disabled 之类等于没关且无痕）；认不出时告警一次再回落默认（默认开）
    return env_flag(gate_key, raw, True)


def _clusters_payload(env_payload, yaml_payload) -> list[dict]:
    """把 env + config.yaml 的项并进簇，gate 项排第一。"""
    from .settings_spec import CLUSTERS

    by_cluster: dict[str, list[dict]] = {}
    for src in (env_payload, yaml_payload):
        for g in (src or {}).get("groups", []):
            for item in g["items"]:
                by_cluster.setdefault(item.get("cluster") or "advanced", []).append(
                    item
                )
    out: list[dict] = []
    for c in CLUSTERS:
        items = by_cluster.get(c.id, [])
        if not items and not c.gate_key:
            continue
        gate_value = _gate_value(c.gate_key) if c.gate_key else None
        if c.gate_key:
            items.sort(key=lambda it: 0 if it.get("key") == c.gate_key else 1)
        out.append(
            {
                "id": c.id,
                "title": c.title,
                "description": c.description,
                "gate_key": c.gate_key,
                "gate_value": gate_value,
                "enabled": gate_value is not False,
                "total": len(items),
                "writable": sum(1 for it in items if it.get("writable")),
                # P4：簇导航直接显示「可写 N / 危险 M」，不必点开才知道哪簇危险键多
                "danger": sum(1 for it in items if it.get("risk") == "danger"),
                "items": items,
            }
        )
    return out


def _ensure_cluster_enabled(spec) -> None:
    """gate 为关时拒绝写同簇其余项（前端灰置只是提示，这里是真门）。"""
    from .settings_spec import CLUSTER_BY_ID

    c = CLUSTER_BY_ID.get(getattr(spec, "cluster", "") or "")
    if c is None or not c.gate_key:
        return
    item_key = getattr(spec, "key", None) or (
        "yaml:" + spec.path if hasattr(spec, "path") else ""
    )
    if item_key == c.gate_key:
        return
    if _gate_value(c.gate_key) is False:
        raise cw.ValueValidationError(f"cluster_disabled:{c.gate_key}")


def _validate_write(key: str, raw: object, *, clear: bool = False):
    """按 key 前缀分派校验；返回 ``(scope, spec, normalized, file_text)``。

    ``yaml:`` 前缀让 .env 与 config.yaml 共用同一套两段确认/审计/回滚，
    又不必给确认码再加一个 scope 维度（key 本身已经绑定进 HMAC）。

    P3：纯函数护栏（URL/路径/枚举/CIDR/token/CSV 数字）都在
    ``cw.validate_value`` 里，第一段与第二段都会走到这里；``clear=True``
    是「清除此值」动作（写空字符串），只对 ``cw.can_clear`` 的键放行。
    legacy 模型键不再拒写——provider 模式下它们等同直接改 .env，提示改由
    确认弹窗的 warning 承担。
    """
    from . import config_yaml as cy

    if key.startswith(cy.YAML_PREFIX):
        if clear:
            raise cw.ValueValidationError("guard_clear_not_allowed")
        try:
            spec, normalized, file_text = cy.validate_value(
                key[len(cy.YAML_PREFIX) :], raw
            )
        except ValueError as e:
            raise cw.ValueValidationError(str(e)) from None
        _ensure_cluster_enabled(spec)
        return "yaml", spec, normalized, file_text
    spec, normalized, file_text = cw.validate_value(key, raw, allow_empty=clear)
    _ensure_cluster_enabled(spec)
    return "env", spec, normalized, file_text


def _write_warning(key: str, scope: str, spec, normalized: object) -> str:
    """写入前确认弹窗追加的影响说明（spec.warning + 值相关补充）。"""
    parts: list[str] = []
    warn = getattr(spec, "warning", "")
    if warn:
        parts.append(warn)
    if (
        scope == "env"
        and key == "AGENT_PERMISSION_LEVEL"
        and str(normalized).lower() == "high"
    ):
        parts.append("新值 high 将开放 run_shell（任意命令执行）")
    if scope == "env" and key in LEGACY_MODEL_KEYS and _has_providers():
        parts.append(
            "此键已迁移到「模型」页的 provider 配置；此处写入等同直接改 .env，模型页仍是首选。"
        )
    return "；".join(parts)


def _tts_endpoint_key_guard(key: str, value: object) -> str | None:
    """H1（REVIEW-858afcc..909e19e）：Web 不允许单独换 TTS 端点。

    settings 的 endpoint/key 是独立键，没有 providers 那种成对绑定；只改 URL
    会让 load_config 沿用旧独立 key 并携带旧 key 给新端点。单次写入无法证明新 key
    属于新端点，因此换端点要求经 SSH 成对修改。清空端点不携凭据，放行；
    首次设置端点且当前没有独立 key 时也可放行。
    """
    if key != "AGENT_TTS_BASE_URL":
        return None
    if not str(value or "").strip():
        return None
    current = (_env_value_or_none("AGENT_TTS_BASE_URL") or "").strip().rstrip("/")
    new = str(value).strip().rstrip("/")
    if current == new:
        return None
    # endpoint 与 key 是两个独立键，单次写入无法证明 key 属于新端点；
    # 已有 key 同样可能属于旧端点，因此换端点只允许经 SSH 成对修改。
    # 首次设置端点且当前没有独立 key 时允许（load_config 不会携凭据）。
    if not current and not (_env_value_or_none("AGENT_TTS_API_KEY") or "").strip():
        return None
    return "guard_tts_endpoint_change_requires_ssh"


async def build_settings(settings_rev: Callable[[str], str]) -> dict:
    """设置视图数据（**只读**）：当前生效值 + 生效时机，绝不包含写入能力。

    ``effective`` 标注的是**生效时机**而不是来源（env 还是 config.yaml 猜了
    也不可靠）：``live`` = 调用时读 env/实时对象，改完下次调用即生效；
    ``boot`` = 启动期装配进对象，改配置文件要重启才生效。降级口径与
    ``build_overview`` 相同：某块取不到只进 ``errors``，该块为 null。
    """
    out: dict[str, Any] = {"generated_at": time.time(), "errors": []}
    # 设置页据此决定是否渲染编辑入口（门禁 = CIDR 已配 + AGENT_WEB_WRITE=1）
    out["write_enabled"] = _write_enabled()
    # env 写面运行期状态单独下发：无 .env 只读时 write_enabled 仍为 True，
    # 前端据此只禁 env 项而保留 config.yaml 与 Provider 写面。
    env_block = cw.env_write_block_reason()
    out["env_write"] = {
        "writable": env_block is None,
        "reason": env_block,
        "scope": "env",
        "path": str(cw.env_file_path()),
    }

    def _fail(section: str, exc: Exception) -> None:
        out["errors"].append(f"{section}: {type(exc).__name__}")

    # 全部设置项（schema 驱动）：env 一份、config.yaml 一份
    try:
        out["settings"] = _env_settings_payload(settings_rev)
    except Exception as e:
        out["settings"] = None
        _fail("settings", e)
    try:
        out["config"] = _yaml_settings_payload(settings_rev)
    except Exception as e:
        out["config"] = None
        _fail("config", e)
    try:
        out["clusters"] = _clusters_payload(out.get("settings"), out.get("config"))
    except Exception as e:
        out["clusters"] = None
        _fail("clusters", e)

    # LLM 线路：model_status 只含模型名与线路类型，不含 api_key/base_url
    # （其 docstring 明文约定，返回值会经模型转述给用户）——设置页直接复用
    try:
        from agentcore.llm.protocols import PROTOCOLS as _LLM_PROTOCOLS
        from agentcore.skills.registry import get_shared_llm_client

        client = get_shared_llm_client()
        out["llm"] = {
            "effective": "live",
            **(client.model_status() or {}),
            # 完整 endpoint 只在这里（鉴权 web 面）出现；model_status/skill 不含
            "providers": (client.provider_status() or {}).get("providers", []),
            # 协议下拉由后端注册表渲染：新增协议不用改前端（与 search formats 同范式）
            "protocols": [
                {"value": name, "label": label}
                for name, label in _LLM_PROTOCOLS.items()
            ],
        }
    except Exception as e:
        out["llm"] = None
        _fail("llm", e)

    # 运行开关：这些函数本来就是调用时读 env，值即当前生效值
    try:
        from plugins.qq_agent_adapter.group_context import context_enabled
        from plugins.qq_agent_adapter.pipeline import vision_enabled
        from plugins.qq_agent_adapter.wakewords import load_wake_words

        out["runtime_flags"] = {
            "effective": "live",
            "vision": vision_enabled(),
            "group_context": context_enabled(),
            # 唤醒词是运营配置（README 明文的配置项），不是用户消息内容
            "wake_words": load_wake_words(),
        }
    except Exception as e:
        out["runtime_flags"] = None
        _fail("runtime_flags", e)

    # 语音页：只回安全摘要，完整端点/凭据仍只存在于服务端配置
    try:
        out["tts"] = _tts_settings_payload()
    except Exception as e:
        out["tts"] = None
        _fail("tts", e)

    # 预算：账本实时值
    try:
        from agentcore.budget import get_budget

        b = get_budget()
        out["budget"] = {
            "effective": "live",
            "daily_tokens": b.daily_tokens,
            "enforce": b.enforce,
            "today": b.today(),
            "cost_today": b.estimate_cost(),
        }
    except Exception as e:
        out["budget"] = None
        _fail("budget", e)

    # 记忆与摘要：engine.config = config.yaml 的 agent: 段（启动期装配），
    # 只取白名单键。例外：max_iterations 支持热更新（config_yaml.apply_runtime），
    # 运行值直接读 engine 属性，避免总览面板显示启动期旧值（REVIEW M-3）。
    try:
        from nonebot import get_driver

        engine = getattr(get_driver(), "_agent_engine", None)
        cfg = dict(getattr(engine, "config", None) or {})
        ms = _memory_summary_from(cfg)
        live_max = getattr(engine, "max_iterations", None)
        if live_max is not None:
            ms["max_iterations"] = int(live_max)
            ms["max_iterations_effective"] = "live"
        out["memory_summary"] = ms
    except Exception as e:
        out["memory_summary"] = None
        _fail("memory_summary", e)

    # RAG：kb 实例即启动期装配结果，describe() 是它的当前生效值
    try:
        from nonebot import get_driver

        kb = getattr(get_driver(), "_agent_kb", None)
        if kb is not None:
            out["rag"] = {"effective": "boot", **(kb.describe() or {})}
        else:
            # kb 未初始化也是"取不到"：必须留痕。否则"driver 已 init 但属性
            # 缺失"与"driver 未 init（这里直接抛）"两条路径行为不一致，
            # 设置页无从区分"没有 RAG"和"没取到"（全量套件实测踩过）
            out["rag"] = None
            _fail("rag", RuntimeError("kb_not_initialized"))
    except Exception as e:
        out["rag"] = None
        _fail("rag", e)

    # 备份归档：config.yaml（启动期生效；改 cron 后需重启——与 admin push 命令
    # 对 push.jobs 的既有口径一致）
    try:
        raw = _boot_config()
        archive = raw.get("archive") or {}
        backup = raw.get("backup") or {}
        out["backup_archive"] = {
            "effective": "boot",
            "archive": {k: archive.get(k) for k in _ARCHIVE_KEYS},
            "backup": {k: backup.get(k) for k in _BACKUP_KEYS},
        }
    except Exception as e:
        out["backup_archive"] = None
        _fail("backup_archive", e)

    # 模型页的 embedding / 搜索配置状态（2026-10-21）：与 llm 块并列，供
    # 「模型」标签渲染 M3/M4 面板。embedding 仍单源（字段名避开 base_url/api_key
    # 子串，用 endpoint_set/key_set）。生效时机：embedding 走 env 派生、启动期
    # 装配（boot）；搜索 providers 每次调用热读 JSON、保存即时生效（live）——
    # 旧注释与 effective 标注把两者一并写成「改后需重启」失实（REVIEW M6）。
    try:
        providers, providers_degraded = _search_providers_admin()
        from agentcore.skills.search_providers import FORMATS as _SEARCH_FORMATS

        out["model_config"] = {
            "effective": "boot",
            "embedding": {
                "model": os.getenv("EMBEDDING_MODEL") or "",
                "dim": os.getenv("EMBEDDING_DIM") or "",
                "endpoint_set": bool((os.getenv("EMBEDDING_BASE_URL") or "").strip()),
                "key_set": bool((os.getenv("EMBEDDING_API_KEY") or "").strip()),
            },
            "search": {
                "effective": "live",
                "lang": os.getenv("SEARCH_LANG") or "zh-CN",
                "max_results": os.getenv("SEARCH_MAX_RESULTS") or "5",
                "providers": providers,
                # M9：JSON 损坏时运行态回落 env 单源——面板如实标记，不装哑巴
                "degraded": providers_degraded,
                # 格式下拉与默认端点提示的单一事实源（search_providers.FORMATS：
                # 有序注册表，含 label 与 default_endpoint）——前端动态渲染，
                # 后端加格式无需再改 JS
                "formats": [
                    {
                        "value": f,
                        "label": spec.label,
                        "default_endpoint": spec.default_endpoint,
                    }
                    for f, spec in _SEARCH_FORMATS.items()
                ],
            },
        }
    except Exception as e:
        out["model_config"] = None
        _fail("model_config", e)

    # MCP 配置页：端点可编辑，token/header/env 值只报是否已设置；运行状态取
    # 进程内 manager。配置保存后需重启（manager 在启动期装配），页面明确标注。
    try:
        from agentcore.mcp.config import load_config as _load_mcp_config

        _mcp_cfg = _load_mcp_config()
        _mcp_runtime: dict[str, dict] = {}
        try:
            from nonebot import get_driver

            _mcp_manager = getattr(get_driver(), "_agent_mcp_manager", None)
            if _mcp_manager is not None:
                _mcp_runtime = {
                    item["id"]: item for item in _mcp_manager.public_status()
                }
        except Exception:
            pass
        out["mcp"] = {
            "effective": "boot",
            "servers": [s.admin_view() for s in _mcp_cfg.servers],
            "runtime": _mcp_runtime,
            "degraded": False,
        }
    except Exception as e:
        out["mcp"] = {
            "effective": "boot",
            "servers": [],
            "runtime": {},
            "degraded": True,
            "error": type(e).__name__,
        }
        _fail("mcp", e)

    return out
