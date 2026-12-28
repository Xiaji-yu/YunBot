"""Web 总览：在浏览器里看运行状态 + 受控写入面。

安全模型——这是本仓新增的攻击面，写错等于把 bot 数据暴露全网：

1. **fail-closed**：未配置 ``AGENT_WEB_TOKEN`` 时**整个 web 面不挂载**。
   默认部署（照抄 .env.example 但没设 token） therefore 没有任何暴露。
2. **登录换会话**：原始 token 只能调 ``POST /api/login``——token（Bearer 头）
   + TOTP 码（写面开启时）双要素换取服务端记账的会话凭证（默认 12h，
   ``AGENT_WEB_SESSION_TTL_MIN`` 可调）。数据面（读+写）只认会话凭证，
   token 直连一律 401——否则 2FA 就被绕过了。会话放 sessionStorage
   （标签页内存，关闭即失效）+ Bearer 头传输，不进 URL。
   只读部署（未开 ``AGENT_WEB_WRITE``）维持纯 token 登录（2FA 的动机是
   保护写面，不给只读部署平添取码负担）。
3. token/会话均从 ``Authorization: Bearer`` 取，恒等比较；**不接受 URL
   query**（query 会进反代/访问日志）。备份下载是唯一例外：POST 确认后以
   一次性 HttpOnly cookie 下发票据（单次 / 90s / 绑定文件名与来源 IP），
   浏览器原生 GET 用它取文件，票据不进 URL。
4. 可选 ``AGENT_WEB_ALLOW_CIDRS`` 源 IP 白名单（登录、数据面与写面统一
   按 ``_login_client_ip`` 的真实客户端 IP 判定）：只有回环或
   ``AGENT_WEB_TRUSTED_PROXIES`` 中的可信反代会采信其
   ``X-Forwarded-For``/``X-Real-IP``（从右往左逐跳剥离可信代理）。反代部署
   时把真实客户端网段写入白名单、把反代地址写入可信代理，二者组合才生效；
   不要把任意客户端都可达的代理地址放进白名单。
5. ``/`` 跳转到 ``/agent-beta``；旧版 ``/agent-web/`` 与新版共用 ``/agent-web/api/*``。
6. **写入**：仅 ``AGENT_WEB_ALLOW_CIDRS`` 已配置 **且** ``AGENT_WEB_WRITE=1``
   时挂载（更严的 fail-closed）。写操作不再逐个收 2FA（2026-10-31 管理员
   定夺前移到登录），但仍保留两段确认：challenge（HMAC 绑定 nonce|key|
   新值|时间戳，5 分钟时效）保证"确认框展示的值 = 实际写入的值"，nonce
   单次消费防重放。每次写入有审计（``diagnostics.record``）与改前备份。
   登录的 TOTP 失败按源 IP 限速（15 分钟 5 次锁定）——6 位码的在线爆破面。

数据口径：所有数字都来自现成来源（``budget`` 账本、``kb.stats()``、
``LLMClient.model_status()``、``driver._agent_*``），取不到就置 null 并在
``errors`` 里说明原因——**不猜、不补零**（恒真数据比没有更糟）。
设置视图（``/api/settings``）额外口径：只展示白名单键、标注生效时机
（即时 / 需重启）、``base_url`` 与 api_key 不进响应体。
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import ipaddress
import json
import math
import os
import secrets
import sys
import time
from typing import Any

from agentcore.diagnostics import (
    recent as _recent_events,  # noqa: F401 - compatibility re-export
)
from plugins.qq_agent_adapter import config_write as cw  # noqa: F401 - compatibility re-export
from plugins.qq_agent_adapter import cron_web  # noqa: F401 - compatibility re-export
from plugins.qq_agent_adapter.web_backup import (
    _DOWNLOAD_COOKIE as _DOWNLOAD_COOKIE,
)
from plugins.qq_agent_adapter.web_backup import (
    _DOWNLOAD_TICKET_TTL as _DOWNLOAD_TICKET_TTL,
)
from plugins.qq_agent_adapter.web_backup import (
    BackupChangedError as BackupChangedError,
)
from plugins.qq_agent_adapter.web_backup import (
    _backup_config_identity as _backup_config_identity,
)
from plugins.qq_agent_adapter.web_backup import (
    _backup_confirmation_value as _backup_confirmation_value,
)
from plugins.qq_agent_adapter.web_backup import (
    _backup_file_identity as _backup_file_identity,
)
from plugins.qq_agent_adapter.web_backup import (
    _backup_items as _backup_items,
)
from plugins.qq_agent_adapter.web_backup import (
    _backup_run_confirmation_value as _backup_run_confirmation_value,
)
from plugins.qq_agent_adapter.web_backup import (
    _backup_settings as _backup_settings,
)
from plugins.qq_agent_adapter.web_backup import (
    _consume_download_ticket as _consume_download_ticket,
)
from plugins.qq_agent_adapter.web_backup import (
    _download_cookie_name as _download_cookie_name,
)
from plugins.qq_agent_adapter.web_backup import (
    _download_ticket_id as _download_ticket_id,
)
from plugins.qq_agent_adapter.web_backup import (
    _find_backup as _find_backup,
)
from plugins.qq_agent_adapter.web_backup import (
    _issue_download_ticket as _issue_download_ticket,
)
from plugins.qq_agent_adapter.web_backup import (
    _take_download_ticket as _take_download_ticket,
)
from plugins.qq_agent_adapter.web_backup import (
    _valid_download_id as _valid_download_id,
)
from plugins.qq_agent_adapter.web_backup import (
    _verify_backup_cached as _verify_backup_cached,
)
from plugins.qq_agent_adapter.web_backup import (
    build_backup as build_backup,
)
from plugins.qq_agent_adapter.web_common import (
    Depends as Depends,
)
from plugins.qq_agent_adapter.web_common import (
    FastAPI,
    HTTPException,
    Request,
    _client_ip,
    _ip_allowed,
    _is_trusted_peer,
    _web_token,
    _write_enabled,
    logger,
)
from plugins.qq_agent_adapter.web_common import (
    FileResponse as FileResponse,
)
from plugins.qq_agent_adapter.web_common import (
    HTMLResponse as HTMLResponse,
)
from plugins.qq_agent_adapter.web_common import (
    JSONResponse as JSONResponse,
)
from plugins.qq_agent_adapter.web_common import (
    Query as Query,
)
from plugins.qq_agent_adapter.web_common import (
    _boot_config as _boot_config,
)
from plugins.qq_agent_adapter.web_common import (
    _env_value_or_none as _env_value_or_none,
)
from plugins.qq_agent_adapter.web_common import (
    _resolve_dir as _resolve_dir,
)
from plugins.qq_agent_adapter.web_common import (
    _write_os_error as _write_os_error,
)
from plugins.qq_agent_adapter.web_group_stats import (
    _GROUP_STATS_TTL as _GROUP_STATS_TTL,
)
from plugins.qq_agent_adapter.web_group_stats import (
    build_group_stats as build_group_stats,
)
from plugins.qq_agent_adapter.web_logs import (
    _LOG_DOWNLOAD_MAX as _LOG_DOWNLOAD_MAX,
)
from plugins.qq_agent_adapter.web_logs import (
    _LOG_GREP_MAX as _LOG_GREP_MAX,
)
from plugins.qq_agent_adapter.web_logs import (
    _LOG_LEVELS as _LOG_LEVELS,
)
from plugins.qq_agent_adapter.web_logs import (
    _LOG_WINDOW_DEFAULT as _LOG_WINDOW_DEFAULT,
)
from plugins.qq_agent_adapter.web_logs import (
    _log_dir as _log_dir,
)
from plugins.qq_agent_adapter.web_logs import (
    _safe_log_name as _safe_log_name,
)
from plugins.qq_agent_adapter.web_logs import (
    list_log_files as list_log_files,
)
from plugins.qq_agent_adapter.web_logs import (
    read_log_window as read_log_window,
)
from plugins.qq_agent_adapter.web_nebula import (
    build_nebula as _build_nebula,
)
from plugins.qq_agent_adapter.web_nebula import (
    build_nebula_item as _build_nebula_item,
)
from plugins.qq_agent_adapter.web_nudge import (
    _nudge_config_path as _nudge_config_path,
)
from plugins.qq_agent_adapter.web_nudge import (
    _nudge_config_payload as _nudge_config_payload,
)
from plugins.qq_agent_adapter.web_nudge import (
    _nudge_service as _nudge_service,
)
from plugins.qq_agent_adapter.web_nudge import (
    build_nudge as build_nudge,
)
from plugins.qq_agent_adapter.web_overview import (
    build_overview as _build_overview,
)
from plugins.qq_agent_adapter.web_page import _PAGE as _PAGE
from plugins.qq_agent_adapter.web_page_beta import _BETA_PAGE as _BETA_PAGE
from plugins.qq_agent_adapter.web_settings import (
    _AGENT_CFG_KEYS as _AGENT_CFG_KEYS,
)
from plugins.qq_agent_adapter.web_settings import (
    _env_settings_payload as _settings_payload_env,
)
from plugins.qq_agent_adapter.web_settings import (
    _gate_value as _gate_value,
)
from plugins.qq_agent_adapter.web_settings import (
    _has_providers as _has_providers,
)
from plugins.qq_agent_adapter.web_settings import (
    _memory_summary_from as _memory_summary_from,
)
from plugins.qq_agent_adapter.web_settings import (
    _search_probe_detail as _search_probe_detail,
)
from plugins.qq_agent_adapter.web_settings import (
    _tts_endpoint_key_guard as _tts_endpoint_key_guard,
)
from plugins.qq_agent_adapter.web_settings import (
    _validate_write as _validate_write,
)
from plugins.qq_agent_adapter.web_settings import (
    _write_warning as _write_warning,
)
from plugins.qq_agent_adapter.web_settings import (
    _yaml_settings_payload as _settings_payload_yaml,
)
from plugins.qq_agent_adapter.web_settings import (
    build_settings as _build_settings,
)
from plugins.qq_agent_adapter.web_state import (
    _backup_job as _backup_job,
)
from plugins.qq_agent_adapter.web_state import (
    _confirm_bases as _confirm_bases,
)
from plugins.qq_agent_adapter.web_state import (
    _download_tickets as _download_tickets,
)
from plugins.qq_agent_adapter.web_state import (
    _group_stats_cache as _group_stats_cache,
)
from plugins.qq_agent_adapter.web_state import (
    _login_fails as _login_fails,
)
from plugins.qq_agent_adapter.web_state import (
    _login_lock_notified as _login_lock_notified,
)
from plugins.qq_agent_adapter.web_state import (
    _nebula_cache as _nebula_cache,
)
from plugins.qq_agent_adapter.web_state import (
    _sessions,
    _used_confirms,
)

PREFIX = "/agent-web"

# ---------- 受控写入（D2-1）+ 登录会话 ----------
# 门禁定稿（BACKLOG D 组）：AGENT_WEB_ALLOW_CIDRS 已配置 **且** AGENT_WEB_WRITE=1，
# 缺一写路由整体不挂载（比读面更严的 fail-closed）。
#
# 2026-10-31 起 2FA 从「每个写操作」挪到「登录」（管理员定夺：每次更新都要私聊
# bot 取码太麻烦）。登录 = web token + TOTP（写面开启时）→ 服务端记账的会话
# 凭证；会话有效期内读写都不再要 2FA。安全性质不弱化的关键在：**原始 web token
# 只能调 /api/login**，不能直接访问任何数据面——否则等于绕过 2FA。会话泄漏 =
# 有效期内可写，以短 TTL（默认 12h）+ sessionStorage（标签页内存）收敛。
_WRITE_WINDOW = 300
_write_lock = asyncio.Lock()
# 会话表：sid → {"at": 签发时间, "ip": 来源}。进程内记账（单进程 asyncio，
# 无跨实例共享需求）；过期懒清理（登录/校验时顺手扫）。不绑 IP：移动网络
# IP 跳变会频繁踢登录，2FA 已是登录时的独立第二因素。
_SESSION_TTL_DEFAULT_MIN = 720  # 12 小时：一个工作日内免重复取码
_SESSION_TTL_MIN_MIN = 5
_ttl_warned = False
# 登录处同源 IP 的 TOTP 失败时间戳序列（REVIEW-1b16fa7..9c2d3c1 H4 的爆破面
# 从写路径平移到登录路径：持 token 者可无限换 6 位 TOTP 码在线爆破——±1 窗 =
# 3 个有效码/10⁶。15 分钟内 5 次失败即锁）。
_LOGIN_FAIL_LIMIT = 5
_LOGIN_FAIL_WINDOW_S = 900
# M-5（REVIEW-4aa677a..7553fa1）：伪造/轮换源 IP 可让失败桶无界增长。窗口
# 过期清理之外再加硬上限，超限按「最久未失败」淘汰——被淘汰的桶等于重新拿
# 到 5 次额度，但只在键数已顶到上限（需先撑满 4096 个活跃桶）时才发生，
# 内存有界优先于完美限速。
_LOGIN_FAIL_MAX_KEYS = 4096
# 已记过「locked」取证事件的 IP（首次进入锁定态记一次；成功登录/键过期时清除
# ——线3-L2：锁定态的后续尝试静默 429，不逐笔刷 recent 面板）
# nonce → 首次命中的时间。判重必须按 **nonce** 记账：原先按 (nonce, 当前窗口)
# 记账，跨窗口边界时同一码的第二次消费会落到新键上被放行（REVIEW
# 26fec4d..3ce6e0a 的 M1，时钟推进复现实锤）。
# MCP 保存确认额外绑定「预览时已有的配置」；nonce -> (时间, 配置指纹)。
# 只存在内存，绝不写盘/日志；与 _used_confirms 一同清理。


def _session_ttl_s() -> float:
    """AGENT_WEB_SESSION_TTL_MIN（分钟，缺省 720=12h，下限 5）。认不出的值
    告警一次后取默认（对齐 boolenv 的「不静默吞错值」纪律）。"""
    global _ttl_warned
    raw = (os.getenv("AGENT_WEB_SESSION_TTL_MIN") or "").strip()
    minutes: float = _SESSION_TTL_DEFAULT_MIN
    if raw:
        try:
            minutes = float(raw)
        except ValueError:
            minutes = math.nan
        if not math.isfinite(minutes):
            if not _ttl_warned:
                logger.warning(
                    "AGENT_WEB_SESSION_TTL_MIN 非法值 %r，取默认 %d 分钟",
                    raw,
                    _SESSION_TTL_DEFAULT_MIN,
                )
                _ttl_warned = True
            minutes = _SESSION_TTL_DEFAULT_MIN
    return max(minutes, _SESSION_TTL_MIN_MIN) * 60


def _create_session(ip: str, *, must_change: bool = False) -> tuple[str, int]:
    sid = secrets.token_urlsafe(32)
    now = time.time()
    ttl = _session_ttl_s()
    _sessions[sid] = {"at": now, "ip": ip, "must_change": bool(must_change)}
    for stale in [k for k, v in _sessions.items() if now - v["at"] > ttl]:
        del _sessions[stale]
    return sid, int(ttl)


def _session_valid(supplied: str) -> bool:
    ent = _sessions.get(supplied)
    if ent is None:
        return False
    if time.time() - ent["at"] > _session_ttl_s():
        _sessions.pop(supplied, None)
        return False
    return True


def _session_requires_password_change(supplied: str) -> bool:
    """会话是否仍处于首次登录强制改密窗口；过期会话顺便清理。"""
    ent = _sessions.get(supplied)
    if ent is None:
        return False
    if time.time() - ent["at"] > _session_ttl_s():
        _sessions.pop(supplied, None)
        return False
    return bool(ent.get("must_change"))


def _login_client_ip(request) -> str:
    """登录限速取真实客户端 IP，但只信任回环或显式代理清单的转发头。

    **从右往左逐跳剥离可信代理**取第一个不可信跳；整条链都可信时取最左。
    旧实现取 XFF 第一跳，而 nginx 的 ``proxy_add_x_forwarded_for`` 是追加不
    清洗——客户端预置的 ``X-Forwarded-For: 1.2.3.4`` 会留在最左边，等于让
    客户端自己决定限速桶（M-5，REVIEW-4aa677a..7553fa1）。
    """
    peer = _client_ip(request)
    try:
        addr = ipaddress.ip_address(peer)
    except ValueError:
        return peer
    if not _is_trusted_peer(addr):
        return peer
    hops = [
        hop.strip()
        for hop in (request.headers.get("x-forwarded-for") or "").split(",")
        if hop.strip()
    ]
    if not hops:
        # X-Real-IP 只有单值、无法逐跳剥离：仍只在 peer 可信时采信，反代必须
        # 覆盖写（proxy_set_header）而非透传客户端提供的同名头
        single = (request.headers.get("x-real-ip") or "").strip()
        hops = [single] if single else []
    if not hops:
        return peer
    parsed = []
    for hop in hops:
        try:
            parsed.append(ipaddress.ip_address(hop))
        except ValueError:
            return peer  # 链上有非法值：fail-closed，不猜
    for candidate in reversed(parsed):
        if not _is_trusted_peer(candidate):
            return str(candidate)
    return str(parsed[0])


def _confirm_token(nonce: str, key: str, file_text: str, ts: int | None = None) -> str:
    """写入 challenge：``f"{ts}:{HMAC}"``——HMAC(web_token, nonce|key|新值|ts)。

    绑定操作防篡改 + **时效**（无时效时一个 (nonce, token) 能无限换码重放）。
    ts 进 token 本体，验证端拆回，调用点无需多传参数；防篡改的意义在"确认框
    展示的值 = 实际写入的值"，2FA 门禁本身已由登录会话承担。
    """
    ts = int(time.time()) if ts is None else ts
    msg = f"{nonce}|{key}|{file_text}|{ts}".encode()
    digest = hmac.new(_web_token().encode(), msg, hashlib.sha256).hexdigest()[:32]
    return f"{ts}:{digest}"


def _consume_confirm(
    nonce: str,
    token: str,
    key: str,
    file_text: str,
) -> str | None:
    """校验并消费确认；返回错误原因，None = 通过。

    ① challenge（HMAC 绑定 nonce|key|值|时间戳，5 分钟时效）防篡改/换值/换键
    （确认框里看到的值与实际写入的值一致，防 XSS/代理层替换）；
    ② nonce 单次有效（防重放），10 分钟后清理过期记录防集合无界增长。
    TOTP 已挪到登录（_login）：写请求本身的门禁是会话凭证，而会话只能由
    token+2FA 换得。
    """
    if not (nonce.isascii() and token.isascii()):
        return "confirm_invalid_or_expired"
    ts_raw, _, digest = token.partition(":")
    if not ts_raw.isdigit() or abs(int(time.time()) - int(ts_raw)) > _WRITE_WINDOW:
        return "confirm_invalid_or_expired"
    if not hmac.compare_digest(
        token, _confirm_token(nonce, key, file_text, int(ts_raw))
    ):
        return "confirm_invalid_or_expired"
    if nonce in _used_confirms:
        return "confirm_reused"
    now = int(time.time())
    _used_confirms[nonce] = now
    for stale in [n for n, t in _used_confirms.items() if t < now - 600]:
        del _used_confirms[stale]
    return None


# ---------- 配置 ----------


# ---------- 待决定区（P4） ----------
# 面板只列最近 10 条悬空投递；完整账目由独立 uncertain 账本保留。
_PENDING_OUTBOX_MAX = 10
# 待处理一次性 job 最多列几条（jobs.json 手写，条数天然不多）
_PENDING_JOBS_MAX = 10


def _public_outbox_entry(e: dict) -> dict:
    """出站日志行的面板形态：只留字段（时间/目标/结果/原因/ref），**无正文**。

    ``detail`` 是调用方给的**原因类型**（超时/连接断开之类），不是消息内容；
    仍按 200 字截断后再出，与 ``agentcore/outbox.py`` 的 ``_DETAIL_MAX`` 同纪律。
    """
    return {
        "ts": float(e.get("ts") or 0),
        "target": str(e.get("target") or ""),
        "outcome": str(e.get("outcome") or ""),
        "ref": str(e.get("ref") or "")[:64],
        "detail": str(e.get("detail") or "")[:200],
    }


def _pending_decisions() -> dict:
    """待决定区（P4）：三类**需要人拍板**的悬空事项，总览面板据此提醒运维。

    为什么单独一块：这三件事的共同点是「发生了但没有结论」——
    ① 出站 ``uncertain``：发出去了、不知道到没到，铁律是绝不自动重发；
    ② 主动投递被全局打扰预算拦下（预算见底，该发的一条都没发出）；
    ③ 一次性 cron job 还没跑成（执行侧跑成即停用落盘——M7；挂在这里的是
    「开着且还没跑成/没跑成功过」的存量）。

    任何一类取不到只进 ``errors``，其余照常返回（与 ``build_overview`` 同口径）。
    内容纪律：只出字段不出正文——job 的 message 一律不给（``CronJob.public()``
    会带前 80 字，这里刻意不用它；目标 ``group:``/``private:`` 与 nudge 配置快照同口径，
    只在鉴权面出现）。
    """
    out: dict[str, Any] = {"errors": []}

    def _fail(section: str, exc: Exception) -> None:
        out["errors"].append(f"pending.{section}: {type(exc).__name__}")

    # ① 出站悬空投递：只读 ``recent``，**绝不用 take_uncertain**——那是一次性消费，
    #    启动通知认过的账不能再被面板再拿一次（否则看起来像没人认领过）。
    try:
        from agentcore import outbox

        uncertain = [_public_outbox_entry(e) for e in outbox.peek_uncertain()]
        out["outbox_uncertain"] = uncertain[-_PENDING_OUTBOX_MAX:]
    except Exception as e:
        out["outbox_uncertain"] = []
        _fail("outbox", e)

    # ② 被全局打扰预算拦下的投递。用进程内共享实例（与三个闸门同一份视图）：
    #    面板要回答的正是「闸门现在看到什么」，另起一个实例读文件反而可能和
    #    闸门的内存计数不一致。
    try:
        from agentcore.scheduler.notify_budget import get_notify_budget

        out["budget_blocked"] = get_notify_budget().blocked_snapshot()
    except Exception as e:
        out["budget_blocked"] = None
        _fail("budget_blocked", e)

    # ③ 待处理的一次性 job。判据是 **state.json 的 last_status**，不是「还在文件里」：
    # `deleteAfterRun` 从来没有删除实现（jobs.json 已回归纯配置、运行态只写
    # sidecar），跑成的 job 也会一直躺在文件里——按「还在文件里 + 开着」判定会让
    # 面板永久挂着一条假阳性（2026-11 评审 M6）。
    try:
        from agentcore.scheduler import jobs as jobs_mod

        rows, parse_errors = jobs_mod.load()
        now_ms = int(time.time() * 1000)
        pending = [
            {
                "id": j.id,
                "name": j.name,
                "to": j.to,
                "cron": j.cron,
                "tz": j.tz,
                "next_run_at_ms": j.next_run_at_ms,
                "last_status": j.last_status,
                # 到点没跑成（崩了/被预算拦了）比「还没到点」更该被看见
                "overdue": bool(j.next_run_at_ms and j.next_run_at_ms < now_ms),
            }
            for j in rows
            if j.delete_after_run and j.enabled and j.last_status != "ok"
        ]
        pending.sort(key=lambda r: (not r["overdue"], r["next_run_at_ms"] or 0))
        out["one_shot_jobs"] = pending[:_PENDING_JOBS_MAX]
        out["one_shot_jobs_total"] = len(pending)
        # jobs.json 里有解析不过的条目：那些任务一条都不会跑，必须让人知道
        out["one_shot_jobs_errors"] = len(parse_errors)
    except Exception as e:
        out["one_shot_jobs"] = []
        _fail("one_shot_jobs", e)

    return out


# ---------- 数据装配（never raises） ----------


# ---------- 设置视图（只读） ----------
# config.yaml 各段**允许展示**的键白名单：设置页是配置明细面，绝不做整段倒出——
# 万一将来有人在某个配置段里放了敏感值，白名单能兜住（与 overview 的"响应体
# 不得含 api_key/base_url/消息正文"同一纪律）。


# ---------- 备份面 ----------
# 只读面展示状态与列表；写操作（立即备份/删除/下载）都要 TOTP 两段确认。
# 列表刻意不做全量 verify：单份 183MB，5s 轮询会把磁盘读爆；校验是显式动作。
_backup_op_lock = asyncio.Lock()
_verify_lock = asyncio.Lock()

# 备份下载票据：POST 验完 2FA 后不再把文件体塞进 fetch 响应（183MB 读成 Blob
# 在手机/内嵌浏览器上会静默失败，2026-10-25 线上：200 后没有任何下载拉起）。
# 改为一次性 HttpOnly cookie + 浏览器原生 GET 流式落盘——URL 不带凭据，票据
# 90s、单次、绑定文件名与来源 IP；GET 只认这张票据，不再要求 Bearer 头
# （导航请求带不上自定义头）。


# provider 文件存在时，这些键只是迁移前的 legacy 入口：再写它们不会改变
# 实际路由（chat 走 provider_chain），必须显式拒写而不是静默无效。


def _settings_rev(key: str) -> str:
    """设置项**当前落盘值**的摘要，写入时做乐观锁比对（P5）。

    两个管理员同时改同一个键时，后写者会静默把前者的值覆盖掉——页面看不出
    任何异常，只是别人的改动凭空消失。把「打开设置页时看到的版本」随写入
    请求带回，服务端在真正落盘前比对：不一致就 409 ``stale_revision``，
    让前端刷新后重试，而不是吃掉别人的改动。

    摘要取自**文件**而不是 ``os.environ``：boot 键改完进程里还是旧值，
    只信 environ 会让「已存盘待重启的值」和「运行中的值」被误判成同一版
    （与 ``_gate_value`` 同口径）。

    读不到文件时返回 ``"unknown"``：此时任何 base_rev 都对不上，写入被
    拒——宁可让管理员重试一次，也不在没有版本信息时放行覆盖。
    """
    from . import config_yaml as cy

    try:
        if key.startswith(cy.YAML_PREFIX):
            import yaml

            from .config_yaml import config_path

            data = yaml.safe_load(config_path().read_text(encoding="utf-8")) or {}
            cur: object = data
            for part in key[len(cy.YAML_PREFIX) :].split("."):
                cur = cur[part]  # type: ignore[index]
            raw = (
                "MISSING"
                if cur is None
                else json.dumps(cur, ensure_ascii=False, sort_keys=True, default=str)
            )
            seed = "yaml:" + key[len(cy.YAML_PREFIX) :] + "=" + raw
        else:
            from .config_write import env_file_path, parse_env_value, read_env_text

            path = env_file_path()
            if not path.is_symlink() and not path.exists():
                # 无 .env 部署（NAS WebUI 纯 environment）：已知只读模式，
                # 安静按 unknown 处理，避免每次轮询给每个 env 键刷 warning
                return "unknown"
            raw = parse_env_value(read_env_text(path), key)
            seed = "env:" + key + "=" + ("MISSING" if raw is None else raw)
    except Exception:
        logger.warning("settings rev 计算失败（%s），按未知版本处理", key)
        return "unknown"
    # M04：secret 项的值摘要用服务端 web token 作 key 的 HMAC，只读会话拿到
    # rev 也无法离线字典验证低熵凭据；非 secret 保持普通摘要（前端只比较
    # 相等/不等，行为兼容）。secret 值变化时 rev 必变。
    secret = False
    if not key.startswith(cy.YAML_PREFIX):
        spec = cw.WRITABLE.get(key)
        secret = bool(getattr(spec, "secret", False))
    if secret:
        return hmac.new(
            _web_token().encode("utf-8"),
            seed.encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()[:16]
    return hashlib.sha256(seed.encode("utf-8")).hexdigest()[:16]


def _stale_revision(key: str, base_rev: str) -> bool:
    """P5：``base_rev`` 与当前落盘值对不上 ⇒ 有人改过，这次写入必须拒。

    单独抽出来是为了**两处都用同一判据**：第一段（发确认码前）先挡一次，
    省掉管理员白跑一趟私聊取 2FA 码；第二段（写锁内）再挡一次，那才是
    真正无竞态的那道——两次确认之间隔着一个 2FA 往返，值随时可能变。
    """
    if not base_rev:
        return False
    current = _settings_rev(key)
    # L05：当前版本读不出来（unknown）时，任何 base_rev（包括字面量
    # "unknown"）都不能视为匹配——没有版本信息时宁可靠管理员重试。
    return current == "unknown" or base_rev != current


async def _context_guard(key: str, file_text: str, request: Request) -> str | None:
    """上下文相关护栏（写路由第一段与第二段都跑）；返回错误码或 None。

    与纯函数护栏分开：这两个判据依赖**当前请求**（访问 IP）或**外部服务**
    （数据库可达性），不能塞进 ``validate_value`` 里做纯函数。
    """
    if key == "AGENT_WEB_ALLOW_CIDRS":
        # 写完就生效的访问白名单：新列表不含当前真实客户端 IP = 保存后本页
        # 立刻进不来（M09：与 _auth/登录白名单同一口径）
        client = _login_client_ip(request)
        try:
            ipaddress.ip_address(client)
        except ValueError:
            return "guard_cidr_invalid"
        rules = [c.strip() for c in file_text.split(",") if c.strip()]
        if not all(cw.is_valid_ip_rule(rule) for rule in rules):
            return "guard_cidr_invalid"
        if not any(cw.ip_rule_matches(client, rule) for rule in rules):
            return "guard_current_ip_required"
    if key == "DATABASE_URL":
        # 写错 DSN 会让 bot 起不来（记忆与知识库全不可用），先连一次再说
        try:
            import asyncpg

            conn = await asyncpg.connect(file_text, timeout=3)
            await conn.close()
        except Exception:
            logger.warning("DATABASE_URL 连通性护栏未通过（写入被拒）")
            return "guard_database_unreachable"
    return None


def _persona_manager():
    """driver 上共享的 PersonaManager；未初始化返回 None（页面降级提示）。"""
    try:
        from nonebot import get_driver

        return getattr(get_driver(), "_agent_persona_manager", None)
    except Exception:
        return None


def _memory_store():
    """driver 上共享的 MemoryStore（群人格读写）；未初始化返回 None。"""
    try:
        from nonebot import get_driver

        return getattr(get_driver(), "_agent_memory", None)
    except Exception:
        return None


# ---------- 记忆星云（只读聚合面） ----------
# 为什么单独开一条路由而不是塞进 build_overview：星云要扫 4 万行知识块计数，
# 放进 5 s 轮询的总览会把首屏拖慢；这里独立缓存 + 手动 refresh。


# ---------- 兼容门面（保持 tests/调用方对 web 的既有访问面） ----------
def _env_settings_payload() -> dict:
    return _settings_payload_env(_settings_rev)


def _yaml_settings_payload() -> dict:
    return _settings_payload_yaml(_settings_rev)


async def build_settings() -> dict:
    return await _build_settings(_settings_rev)


async def build_overview() -> dict:
    return await _build_overview(_pending_decisions)


async def build_nebula(refresh: bool = False) -> dict:
    return await _build_nebula(_memory_store, refresh)


async def build_nebula_item(kind: str, item_id: str | int) -> dict | None:
    return await _build_nebula_item(_memory_store, kind, item_id)


def _mount_core_routes(app, _auth) -> None:
    from plugins.qq_agent_adapter.web_routes_core import mount

    mount(app, _auth, sys.modules[__name__])


def _mount_backup_write_routes(app, _auth) -> None:
    from plugins.qq_agent_adapter.web_routes_backup import mount

    mount(app, _auth, sys.modules[__name__])


def _mount_cron_write_routes(app, _auth) -> None:
    from plugins.qq_agent_adapter.web_routes_cron import mount

    mount(app, _auth, sys.modules[__name__])


def _mount_settings_write_routes(app, _auth) -> None:
    from plugins.qq_agent_adapter.web_routes_settings import mount

    mount(app, _auth, sys.modules[__name__])


def _mount_llm_provider_routes(app, _auth) -> None:
    from plugins.qq_agent_adapter.web_routes_llm_provider import mount

    mount(app, _auth, sys.modules[__name__])


def _mount_search_provider_routes(app, _auth) -> None:
    from plugins.qq_agent_adapter.web_routes_search_provider import mount

    mount(app, _auth, sys.modules[__name__])


def _mount_mcp_routes(app, _auth) -> None:
    from plugins.qq_agent_adapter.web_routes_mcp import mount

    mount(app, _auth, sys.modules[__name__])


def _mount_nudge_write_routes(app, _auth) -> None:
    from plugins.qq_agent_adapter.web_routes_nudge import mount

    mount(app, _auth, sys.modules[__name__])


def _mount_persona_write_routes(app, _auth) -> None:
    from plugins.qq_agent_adapter.web_routes_personas import mount

    mount(app, _auth, sys.modules[__name__])


def _mount_reboot_routes(app, _auth) -> None:
    from plugins.qq_agent_adapter.web_routes_reboot import mount

    mount(app, _auth, sys.modules[__name__])


def mount_web(app=None) -> bool:
    """把只读总览挂到 ASGI 应用上；返回是否挂载。

    ``app`` 为 None 时取 NoneBot 的 app（生产路径）。测试可传独立 FastAPI
    实例，避免污染全局 NoneBot 应用。未配 token / 取不到 app 都不挂载。
    """
    token = _web_token()
    if not token:
        logger.info("web 总览未挂载：AGENT_WEB_TOKEN 未配置（fail-closed）")
        return False
    if not token.isascii():
        # compare_digest 对非 ASCII str 抛 TypeError（会变 500 而非 401），
        # 整个 web 面不可用——挂载期直接拒绝并给出可行动的告警
        logger.error(
            "web 总览未挂载：AGENT_WEB_TOKEN 含非 ASCII 字符，请改用纯 ASCII token"
        )
        return False
    if Request is None or FastAPI is None:
        logger.info("web 总览未挂载：当前环境没有 fastapi")
        return False
    try:
        if app is None:
            from nonebot import get_app

            app = get_app()
        if not isinstance(app, FastAPI):
            logger.warning("web 总览未挂载：当前 driver 的 app 不是 FastAPI 实例")
            return False

        async def _auth(request: Request) -> None:
            # M09：数据面与登录/写面统一按真实客户端 IP（可信反代后的 XFF）
            # 判定白名单，避免反代部署下登录 200、后续数据请求 403 的口径分裂。
            if not _ip_allowed(_login_client_ip(request)):
                raise HTTPException(status_code=403, detail="source ip not allowed")
            header = request.headers.get("authorization") or ""
            supplied = header[7:].strip() if header[:7].lower() == "bearer " else ""
            # 数据面只认登录签发的会话凭证：会话只能由 token(+2FA) 经
            # /api/login 换得。原始 web token 在这里**必须**失效，否则
            # 持 token 者绕过 2FA 直连写面，登录门形同虚设。
            if not supplied or not _session_valid(supplied):
                raise HTTPException(status_code=401, detail="invalid session")
            # 首次登录（尚未设置自设密码）只允许改密与登出：登录响应已带
            # must_change_password，后端仍逐请求复核，防前端漏跳/直接调 API。
            if _session_requires_password_change(
                supplied
            ) and not request.url.path.endswith(
                ("/api/account/password", "/api/logout")
            ):
                raise HTTPException(status_code=403, detail="password_change_required")

        def _make_write_auth(session_auth):
            async def _auth(request: Request) -> None:
                # 写路由挂载后仍可能被运行期设置写面关闭 AGENT_WEB_WRITE：
                # 每个写请求实时复核门禁，避免「关闭写面后旧会话仍可写」。
                if not _write_enabled():
                    raise HTTPException(status_code=403, detail="write_disabled")
                await session_auth(request)

            return _auth

        _write_auth = _make_write_auth(_auth)
        _mount_core_routes(app, _auth)
        if _write_enabled():
            _mount_backup_write_routes(app, _write_auth)
            _mount_cron_write_routes(app, _write_auth)
            _mount_settings_write_routes(app, _write_auth)
            _mount_llm_provider_routes(app, _write_auth)
            _mount_search_provider_routes(app, _write_auth)
            _mount_mcp_routes(app, _write_auth)
            _mount_nudge_write_routes(app, _write_auth)
            _mount_persona_write_routes(app, _write_auth)
            _mount_reboot_routes(app, _write_auth)

        logger.info("Web 已挂载：/agent-beta（默认）、%s/（旧版）", PREFIX)
        return True
    except Exception:
        logger.exception("web 总览挂载失败（不影响 bot 运行）")
        return False
