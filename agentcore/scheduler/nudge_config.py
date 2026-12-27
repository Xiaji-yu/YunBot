"""主动联系配置 schema、解析与原子持久化。"""

from __future__ import annotations

import hashlib
import json
import logging
import math
import os
import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from agentcore.scheduler.events import DEFAULT_EVENT_WORDS
from agentcore.scheduler.notify_budget import open_part_0600
from agentcore.scheduler.push import parse_target

# 与旧模块保持同一 logger 名称，日志过滤和 caplog 约定不变。
logger = logging.getLogger("agentcore.scheduler.nudge")


OWNER = "__nudge__"
ACTION_NUDGE = "nudge"

# 真人 QQ 号是 ASCII 数字，不会与这个系统用户名撞名
DEFAULT_CONFIG_FILE = "data/nudge.json"
DEFAULT_HOTSPOT_FILE = "data/nudge-hotspot.json"
DEFAULT_NICKNAME = "夏祭"

# 未回复上限（含告别那一条）
MAX_UNANSWERED = 3
# 默认静默时段：23:30–10:00（跨零点）。来源：用户常在 00–06 点活跃，
# 08:00 解除静默大概率是他刚睡下 3–4 小时（日志实测）
DEFAULT_QUIET_START = "23:30"
DEFAULT_QUIET_END = "10:00"
# 晚睡保护：最后一条消息晚于该时刻 → 最早发送时间再推迟 late_night_extra
DEFAULT_LATE_NIGHT_AFTER = "01:00"
DEFAULT_LATE_NIGHT_EXTRA = 6 * 3600
# 活跃聊天保护：你最后一条消息后这么久内绝不主动（含爆点）
DEFAULT_MIN_IDLE = 30 * 60
# 第 1 条：最后一条消息后 6–24h 随机；第 2 条：第 1 条后 +48h；
# 第 3 条：第 14 天的告别
DEFAULT_FIRST_MIN = 6 * 3600
DEFAULT_FIRST_MAX = 24 * 3600
DEFAULT_SECOND_DELAY = 48 * 3600
DEFAULT_GOODBYE_DAYS = 14

_MAX_CHARS = 60
_MAX_RECENT_TEXTS = 5
_STATE_KEY_GUARD = 200  # params 体积护栏：异常膨胀时告警（不清数据）

_NORMAL_TASK = (
    "写一条自然的搭话：可以分享一个你刚想到的点、接一下你们最近聊过的话题，"
    "或者随便问一句他今天怎么样。可以提问也可以不提问，看话题合不合适。"
)
_GOODBYE_TASK = (
    "你有一段时间没等到他回复了。写一句简短的告别：让他知道你会先安静一阵，"
    "想聊了他随时开口。语气要轻，不要抱怨、不要质问、不要撒娇过头。"
)

# 称呼只从"第一人称"事实里取：facts 里同时存在「用户昵称为夏祭」与
# 「用户提及的夏祭是其所在群的群成员」——后者是第三人称，匹配上就会把
# 群成员当成用户本人（2026-10-23  facts 实测）。
_NICKNAME_RES = [
    re.compile(p)
    for p in (
        r"用户昵称为([^，。；、\s\"'“”‘’]{1,12})",
        r"用户希望被称呼为([^，。；、\s\"'“”‘’]{1,12})",
        r"用户称呼自己为([^，。；、\s\"'“”‘’]{1,12})",
        r"用户要求称呼(?:我|自己)为([^，。；、\s\"'“”‘’]{1,12})",
        r"叫我([^，。；、\s\"'“”‘’]{1,12})",
    )
]
# 「在忙 / 别烦」类回复 → 暂停 24h。刻意保守：只列明确说法，
# 不匹配"我不忙"（没有对应词条），误判代价是少发一条而非多发一条。
_BUSY_RE = re.compile(
    r"(在忙|正忙|忙着呢|没空|没时间|别烦|别打扰|不想聊|别发了|先不聊|"
    r"稍后聊|晚点聊|在开会|工作中|别找我)"
)
_CONTROL_CHAR_RE = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")


# ---------------------------------------------------------------------------
# 配置


def _env_flag(env, name: str) -> bool | None:
    """布尔 env：``0/false/no/off`` 为关，``1/true/yes/on`` 为开，空/脏值 None。"""
    raw = str(env.get(name) or "").strip().lower()
    if not raw:
        return None
    if raw in {"0", "false", "no", "off"}:
        return False
    if raw in {"1", "true", "yes", "on"}:
        return True
    logger.warning("%s=%r 不是布尔，已忽略（按配置文件取值）", name, raw)
    return None


def _env_str(env, name: str) -> str:
    return str(env.get(name) or "").strip()


def _coerce_bool(raw, default: bool, *, name: str) -> bool:
    """配置文件里的布尔：容忍 ``"false"``/``"0"`` 这类字符串。

    不能直接用 ``bool(raw)``：JSON 里写成 ``"enabled": "false"`` 时 ``bool``
    为 True——这是"手滑就打开主动发言"的危险方向，必须按字面解析。
    """
    if raw is None or raw == "":
        return default
    if isinstance(raw, bool):
        return raw
    if isinstance(raw, int | float) and raw in (0, 1):
        return bool(raw)
    text = str(raw).strip().lower()
    if text in {"1", "true", "yes", "on"}:
        return True
    if text in {"0", "false", "no", "off"}:
        return False
    logger.warning("nudge: %s=%r 不是布尔，回退 %s", name, raw, default)
    return default


def _parse_hhmm(value, default: str) -> str:
    """``HH:MM`` 归一；非法值告警并回退默认（启动不能被一个笔误炸掉）。"""
    text = str(value or "").strip()
    m = re.fullmatch(r"(\d{1,2}):(\d{1,2})", text)
    if not m:
        if value not in (None, ""):
            logger.warning("nudge: 时刻 %r 不是 HH:MM，回退 %s", value, default)
        return default
    hh, mm = int(m.group(1)), int(m.group(2))
    if hh > 23 or mm > 59:
        logger.warning("nudge: 时刻 %r 越界，回退 %s", value, default)
        return default
    return f"{hh:02d}:{mm:02d}"


def _minutes(hhmm: str) -> int:
    hh, mm = hhmm.split(":")
    return int(hh) * 60 + int(mm)


def _clamp_int(value, default: int, *, minimum: int, maximum: int, name: str) -> int:
    if isinstance(value, float) and not math.isfinite(value):
        logger.warning("nudge: %s=%r 不是有限数字，回退 %s", name, value, default)
        return default
    try:
        out = int(value)
    except (TypeError, ValueError, OverflowError):
        if value not in (None, ""):
            logger.warning("nudge: %s=%r 不是整数，回退 %s", name, value, default)
        return default
    if out < minimum or out > maximum:
        logger.warning("nudge: %s=%s 超出 [%s,%s]，已钳制", name, out, minimum, maximum)
        return max(minimum, min(maximum, out))
    return out


@dataclass
class NudgeConfig:
    """主动联系的全部可调参数（``data/nudge.json`` 的 schema）。"""

    enabled: bool = False
    targets: list[str] = field(default_factory=list)
    quiet_start: str = DEFAULT_QUIET_START
    quiet_end: str = DEFAULT_QUIET_END
    late_night_after: str = DEFAULT_LATE_NIGHT_AFTER
    late_night_extra_seconds: int = DEFAULT_LATE_NIGHT_EXTRA
    min_idle_seconds: int = DEFAULT_MIN_IDLE
    first_min_seconds: int = DEFAULT_FIRST_MIN
    first_max_seconds: int = DEFAULT_FIRST_MAX
    second_delay_seconds: int = DEFAULT_SECOND_DELAY
    goodbye_after_days: int = DEFAULT_GOODBYE_DAYS
    max_unanswered: int = MAX_UNANSWERED
    busy_pause_seconds: int = 24 * 3600
    # 当日普通搭话条数上限；0 = 不限（与 push.daily_cap_per_target 同口径）
    daily_cap_normal: int = 1
    max_daily_total: int = 3
    max_chars: int = _MAX_CHARS
    nickname: str = ""
    tick_seconds: int = 600
    retry_delay_seconds: int = 300
    max_retry_delay_seconds: int = 86400
    max_failures: int = 5
    # ---- 热点（P2）----
    hot_topics: bool = False
    hot_poll_hours: int = 4
    hot_tech_queries: list[str] = field(
        default_factory=lambda: ["AI 大模型", "人工智能 新品", "芯片 科技", "开源 模型"]
    )
    hot_general_queries: list[str] = field(
        default_factory=lambda: ["今日热点", "国内新闻", "科技 新闻"]
    )
    # 领域词：命中即算 tech 类；重大词：命中算 general 但值得看
    hot_domain_terms: list[str] = field(
        default_factory=lambda: [
            "后端",
            "安全",
            "漏洞",
            "CVE",
            "AI",
            "大模型",
            "运维",
            "容器",
            "Kubernetes",
            "前端",
            "芯片",
            "开源",
            "数据库",
            "云",
            "API",
        ]
    )
    hot_major_terms: list[str] = field(
        default_factory=lambda: [
            "宕机",
            "断网",
            "泄露",
            "收购",
            "发布",
            "上线",
            "监管",
            "裁员",
            "漏洞",
            "攻击",
            "封锁",
            "涨价",
            "停服",
        ]
    )
    # 禁区：命中即丢（政治/伤亡/医疗/荐股/塌房一类）
    hot_banned_terms: list[str] = field(
        default_factory=lambda: [
            "政治",
            "选举",
            "总统",
            "战争",
            "空袭",
            "死亡",
            "遇难",
            "地震",
            "疫情",
            "确诊",
            "荐股",
            "涨停",
            "暴跌",
            "塌房",
            "离婚",
            "分手",
        ]
    )
    # 自媒体/聚合站黑名单（按域名子串匹配）
    hot_source_blacklist: list[str] = field(default_factory=list)
    hot_break_score: int = 8
    hot_candidate_score: int = 6
    # ≥9 分可把当天上限从 3 破例到 4
    hot_override_score: int = 9
    breaking_override_cap: int = 4
    hot_candidate_ttl_hours: int = 12
    hot_dedupe_days: int = 90
    hot_break_dedupe_hours: int = 24
    hot_max_results: int = 5
    hot_max_polls_per_day: int = 15
    hot_tech_weight: float = 0.7
    hot_general_weight: float = 0.5
    # ---- 记忆事件（P3）----
    memory_events: bool = False
    event_lookahead_days: int = 60
    event_max_pending: int = 20
    event_followup_hours: int = 24
    # 事件词表（Web 可改）：键来自 DEFAULT_EVENT_WORDS，未收录的词按"约会"处理
    event_words: list[str] = field(default_factory=lambda: list(DEFAULT_EVENT_WORDS))

    def quiet_window(self) -> tuple[int, int]:
        return _minutes(self.quiet_start), _minutes(self.quiet_end)


def config_revision(cfg: NudgeConfig) -> str:
    """有效配置的稳定指纹，用于 Web 两段确认的乐观并发校验。"""
    text = json.dumps(
        asdict(cfg), ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


_KNOWN_KEYS = set(NudgeConfig().__dataclass_fields__)


def _coerce_list(raw, name: str, *, limit: int = 20, max_len: int = 40) -> list[str]:
    """字符串列表收敛：只留非空串、去重、限长（防一份配置把 prompt 撑爆）。"""
    if raw is None:
        return []
    if not isinstance(raw, list):
        logger.warning("nudge: %s 不是列表，已忽略", name)
        return []
    out: list[str] = []
    for item in raw[:limit]:
        text = _CONTROL_CHAR_RE.sub("", str(item or "")).strip()[:max_len]
        if text and text not in out:
            out.append(text)
    return out


def _coerce_float(raw, default: float, *, low: float, high: float, name: str) -> float:
    try:
        value = float(raw)
    except (TypeError, ValueError, OverflowError):
        if raw not in (None, ""):
            logger.warning("nudge: %s=%r 不是数字，回退 %s", name, raw, default)
        return default
    if not math.isfinite(value):
        logger.warning("nudge: %s=%r 不是有限数字，回退 %s", name, raw, default)
        return default
    if not (low <= value <= high):
        logger.warning("nudge: %s=%s 超出 [%s,%s]，已钳制", name, value, low, high)
        return max(low, min(high, value))
    return value


_INT_SPECS = (
    ("late_night_extra_seconds", 0, 24 * 3600),
    ("min_idle_seconds", 0, 24 * 3600),
    ("first_min_seconds", 60, 30 * 24 * 3600),
    ("first_max_seconds", 60, 30 * 24 * 3600),
    ("second_delay_seconds", 3600, 30 * 24 * 3600),
    ("goodbye_after_days", 1, 365),
    ("max_unanswered", 1, 10),
    ("busy_pause_seconds", 0, 30 * 24 * 3600),
    ("daily_cap_normal", 0, 50),
    ("max_daily_total", 1, 50),
    ("max_chars", 10, 500),
    ("tick_seconds", 30, 24 * 3600),
    ("retry_delay_seconds", 30, 86400),
    ("max_retry_delay_seconds", 60, 7 * 86400),
    ("max_failures", 1, 50),
    ("hot_poll_hours", 1, 24),
    ("hot_break_score", 1, 10),
    ("hot_candidate_score", 1, 10),
    ("hot_override_score", 1, 10),
    ("breaking_override_cap", 1, 20),
    ("hot_candidate_ttl_hours", 1, 72),
    ("hot_dedupe_days", 1, 3650),
    ("hot_break_dedupe_hours", 1, 720),
    ("hot_max_results", 1, 20),
    ("hot_max_polls_per_day", 1, 200),
    ("event_lookahead_days", 1, 365),
    ("event_max_pending", 1, 100),
    ("event_followup_hours", 0, 168),
)
_FLOAT_SPECS = (
    ("hot_tech_weight", 0.0, 1.0),
    ("hot_general_weight", 0.0, 1.0),
)
_BOOL_FIELDS = ("enabled", "hot_topics", "memory_events")
_HHMM_FIELDS = ("quiet_start", "quiet_end", "late_night_after")
# (字段名, 条数上限, 单条长度上限, 空结果是否回退默认)
_LIST_SPECS = (
    ("hot_tech_queries", 20, 40, True),
    ("hot_general_queries", 20, 40, True),
    ("hot_domain_terms", 40, 40, False),
    ("hot_major_terms", 40, 40, False),
    ("hot_banned_terms", 60, 40, False),
    ("hot_source_blacklist", 40, 80, False),
)


def _coerce_scalars(cfg: NudgeConfig, raw: dict) -> None:
    for name in _BOOL_FIELDS:
        setattr(cfg, name, _coerce_bool(raw.get(name), getattr(cfg, name), name=name))
    for name in _HHMM_FIELDS:
        setattr(cfg, name, _parse_hhmm(raw.get(name), getattr(cfg, name)))
    for name, minimum, maximum in _INT_SPECS:
        setattr(
            cfg,
            name,
            _clamp_int(
                raw.get(name),
                getattr(cfg, name),
                minimum=minimum,
                maximum=maximum,
                name=name,
            ),
        )
    for name, low, high in _FLOAT_SPECS:
        setattr(
            cfg,
            name,
            _coerce_float(
                raw.get(name), getattr(cfg, name), low=low, high=high, name=name
            ),
        )


def _coerce_lists(cfg: NudgeConfig, raw: dict) -> None:
    for name, limit, max_len, keep_default_on_empty in _LIST_SPECS:
        # L09：缺省/None 保留默认；显式 [] 必须尊重为空（可清空 round-trip）。
        if keep_default_on_empty and (name not in raw or raw.get(name) is None):
            setattr(cfg, name, list(getattr(cfg, name)))
            continue
        value = _coerce_list(raw.get(name), name, limit=limit, max_len=max_len)
        setattr(cfg, name, value)


def _fix_pair_order(cfg: NudgeConfig) -> None:
    """成对阈值：顺序反了就互换（配置笔误不该让功能静默失效）。"""
    if cfg.first_max_seconds < cfg.first_min_seconds:
        logger.warning(
            "nudge: first_max(%s) < first_min(%s)，已互换",
            cfg.first_max_seconds,
            cfg.first_min_seconds,
        )
        cfg.first_min_seconds, cfg.first_max_seconds = (
            cfg.first_max_seconds,
            cfg.first_min_seconds,
        )
    if cfg.hot_candidate_score > cfg.hot_break_score:
        logger.warning(
            "nudge: hot_candidate_score(%s) > hot_break_score(%s)，已互换",
            cfg.hot_candidate_score,
            cfg.hot_break_score,
        )
        cfg.hot_candidate_score, cfg.hot_break_score = (
            cfg.hot_break_score,
            cfg.hot_candidate_score,
        )


def _coerce_targets(raw: dict) -> list[str]:
    targets: list[str] = []
    seen: set[str] = set()
    for item in raw.get("targets") or []:
        target = str(item or "").strip()
        parsed = parse_target(target)
        if parsed is None:
            logger.warning("nudge: 目标 %r 非法（应为 private:<QQ号>），已跳过", target)
            continue
        kind, _ident = parsed
        if kind != "private":
            # v1 只做私聊：群主动发言是另一套 ACL 与体验问题，先不做
            logger.warning("nudge: 暂不支持群目标 %r，已跳过", target)
            continue
        # M27：按解析后的规范身份去重（前导零与无前导零视为同一 QQ），
        # 存储/建行也使用规范身份，避免同一 QQ 建出两条调度行。
        canonical = f"{kind}:{_ident}"
        if canonical in seen:
            continue
        seen.add(canonical)
        targets.append(canonical)
    return targets


def _coerce(raw: dict) -> NudgeConfig:
    """把任意 dict 收敛成 NudgeConfig：未知键告警、越界钳制、目标去重校验。"""
    unknown = sorted(set(raw) - _KNOWN_KEYS)
    if unknown:
        logger.warning("nudge: 配置含未知键 %s（已忽略，可能是拼写错误）", unknown)
    cfg = NudgeConfig()
    _coerce_scalars(cfg, raw)
    _coerce_lists(cfg, raw)
    _fix_pair_order(cfg)

    raw_words = raw.get("event_words")
    if raw_words is None:
        cfg.event_words = list(cfg.event_words)
    else:
        # 显式空列表 = 关闭全部事件词；不能用 ``or`` 回退默认（否则关不掉）
        cfg.event_words = _coerce_list(raw_words, "event_words", limit=60, max_len=12)

    nickname = str(raw.get("nickname") or "").strip()
    cfg.nickname = _CONTROL_CHAR_RE.sub("", nickname)[:12]
    cfg.targets = _coerce_targets(raw)
    return cfg


def default_config() -> NudgeConfig:
    return NudgeConfig()


def load_nudge_config(
    path: str | Path | None = None,
    *,
    config: dict | None = None,
    env=None,
) -> NudgeConfig:
    """读配置：env 总开关 > ``data/nudge.json`` > ``config.yaml`` 的 nudge 段 > 内置默认。

    文件缺失/损坏都**不抛异常**：回退到 config.yaml seed 或默认值并告警——
    主动联系是增益功能，不能因为它把 bot 启动搞崩。
    """
    env = os.environ if env is None else env
    cfg_path = Path(
        _env_str(env, "AGENT_NUDGE_CONFIG") or str(path or DEFAULT_CONFIG_FILE)
    )
    raw: dict = {}
    seed = (config or {}).get("nudge") if isinstance(config, dict) else None
    if isinstance(seed, dict):
        raw = dict(seed)
    try:
        text = cfg_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        if seed:
            logger.info("nudge: %s 不存在，先用 config.yaml 的 nudge 段", cfg_path)
    except OSError:
        logger.warning("nudge: 读取 %s 失败，用默认配置", cfg_path, exc_info=True)
    else:
        try:
            loaded = json.loads(text)
        except Exception:
            logger.warning(
                "nudge: %s 不是合法 JSON，已忽略该文件（用默认/seed 配置）", cfg_path
            )
        else:
            if isinstance(loaded, dict):
                raw = loaded
            else:
                logger.warning("nudge: %s 顶层不是对象，已忽略", cfg_path)

    cfg = _coerce(raw)
    return apply_env_overrides(cfg, env)


def apply_env_overrides(cfg: NudgeConfig, env=None) -> NudgeConfig:
    """把 AGENT_NUDGE_ENABLED / AGENT_NUDGE_TICK 叠加到配置（effective 视图）。"""
    env = os.environ if env is None else env
    tick = _env_str(env, "AGENT_NUDGE_TICK")
    if tick:
        # 运维旋钮：检查间隔与 enabled 一样走 env（其余参数在配置文件里）
        cfg.tick_seconds = _clamp_int(
            tick,
            cfg.tick_seconds,
            minimum=30,
            maximum=24 * 3600,
            name="AGENT_NUDGE_TICK",
        )
    switch = _env_flag(env, "AGENT_NUDGE_ENABLED")
    if switch is not None:
        if switch != cfg.enabled:
            logger.info(
                "nudge: AGENT_NUDGE_ENABLED 覆盖配置 enabled=%s → %s",
                cfg.enabled,
                switch,
            )
        cfg.enabled = switch
    return cfg


# C2/C3（REVIEW 2026-11-02）：.part 必须**创建即 0600**。
# 旧实现 write_text 走 umask 先落 0644，chmod 之前那一跳对同机其它本地用户可读
# （配置里有 target = 真实 QQ 号；热点状态同理）。


def save_nudge_config(path: str | Path, cfg: NudgeConfig) -> bool:
    """原子写配置（.part + os.replace，0600）。失败只告警并返回 False。"""
    target = Path(path)
    payload = {
        "enabled": cfg.enabled,
        "targets": cfg.targets,
        "quiet_start": cfg.quiet_start,
        "quiet_end": cfg.quiet_end,
        "late_night_after": cfg.late_night_after,
        "late_night_extra_seconds": cfg.late_night_extra_seconds,
        "min_idle_seconds": cfg.min_idle_seconds,
        "first_min_seconds": cfg.first_min_seconds,
        "first_max_seconds": cfg.first_max_seconds,
        "second_delay_seconds": cfg.second_delay_seconds,
        "goodbye_after_days": cfg.goodbye_after_days,
        "max_unanswered": cfg.max_unanswered,
        "busy_pause_seconds": cfg.busy_pause_seconds,
        "daily_cap_normal": cfg.daily_cap_normal,
        "max_daily_total": cfg.max_daily_total,
        "max_chars": cfg.max_chars,
        "nickname": cfg.nickname,
        "tick_seconds": cfg.tick_seconds,
        "retry_delay_seconds": cfg.retry_delay_seconds,
        "max_retry_delay_seconds": cfg.max_retry_delay_seconds,
        "max_failures": cfg.max_failures,
        "hot_topics": cfg.hot_topics,
        "hot_poll_hours": cfg.hot_poll_hours,
        "hot_tech_queries": cfg.hot_tech_queries,
        "hot_general_queries": cfg.hot_general_queries,
        "hot_domain_terms": cfg.hot_domain_terms,
        "hot_major_terms": cfg.hot_major_terms,
        "hot_banned_terms": cfg.hot_banned_terms,
        "hot_source_blacklist": cfg.hot_source_blacklist,
        "hot_break_score": cfg.hot_break_score,
        "hot_candidate_score": cfg.hot_candidate_score,
        "hot_override_score": cfg.hot_override_score,
        "breaking_override_cap": cfg.breaking_override_cap,
        "hot_candidate_ttl_hours": cfg.hot_candidate_ttl_hours,
        "hot_dedupe_days": cfg.hot_dedupe_days,
        "hot_break_dedupe_hours": cfg.hot_break_dedupe_hours,
        "hot_max_results": cfg.hot_max_results,
        "hot_max_polls_per_day": cfg.hot_max_polls_per_day,
        "hot_tech_weight": cfg.hot_tech_weight,
        "hot_general_weight": cfg.hot_general_weight,
        "memory_events": cfg.memory_events,
        "event_lookahead_days": cfg.event_lookahead_days,
        "event_max_pending": cfg.event_max_pending,
        "event_followup_hours": cfg.event_followup_hours,
        "event_words": cfg.event_words,
    }
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        part = Path(f"{target}.part")
        # C2（REVIEW 2026-11-02）：创建即 0600，不要 write_text 后补 chmod
        with open_part_0600(part) as fh:
            fh.write(json.dumps(payload, ensure_ascii=False, indent=2).encode("utf-8"))
        os.replace(part, target)
        return True
    except OSError:
        logger.warning("nudge: 配置写入失败（%s）", target, exc_info=True)
        return False
