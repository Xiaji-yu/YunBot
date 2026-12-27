"""OpenClaw 兼容的 cron 任务（``data/cron/jobs.json``，2026-11-01 P2 批移植重构）。

来源：UGREEN 分支 a7e221b 的骨架（格式与 OpenClaw 互拷兼容），按
AC-group-guest-mode.md D2 改造：

1. **出沙箱**：默认目录从 LLM 沙箱（data/workspace 下）→ ``data/cron``——LLM
   沙箱（fs_write 可达区）里不放任何持久化配置（H1）；修改通道 = SSH / web 面 /
   QQ 私聊命令（superuser），**LLM 全通道不可达**（workspace_purity 守卫钉住，
   本文件不得再出现沙箱内 cron 路径的字面串）。
2. **state 拆 sidecar**（M4）：``jobs.json`` 回归纯配置（手改即生效、USB 冷备、
   与 OpenClaw 互拷干净——那边文件里的 ``state`` 字段导入时作初值、之后忽略）；
   运行态写 ``state.json``，执行体回写不再触碰配置文件。
3. jobs.json 不入库（含真实投递目标，H2 教训）；模板在
   ``docs/examples/cron-jobs.example.json``；整目录 gitignore。

**文件形态**（未出现的字段忽略不报错，向前兼容 OpenClaw 的增量字段）::

    {
      "version": 1,
      "jobs": [{
        "id": "c2bfdcf1fba388b7",          # 缺省由 name 派生（unicode slug）
        "name": "每3小时用电用水报告",
        "enabled": true,                    # 新任务建议先 false 试跑再开
        "schedule": {"kind": "cron", "expr": "0 */3 * * *", "tz": "Asia/Shanghai"},
        "payload": {
          "kind": "agent_turn",             # 只此一种：到点让 agent 跑一轮并投递
          "message": "执行 ... 把 stdout 原样发到群聊",
          "channel": "onebot",
          "to": "group:123456789"          # 复用 push.parse_target
        },
        "deleteAfterRun": false
      }]
    }

**与 env 驱动的系统任务的分工**：jobs.json 只接管 ``payload.kind == "agent_turn"``；
kb_digest / db_backup / 群统计 / 提醒轮询仍是系统运维任务，继续走 env——用
agent_turn 间接表达它们只会更脆（多一层 LLM 依赖，失败时连备份都不做）。
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import logging
import os
import re
import shutil
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentcore import tz as agent_tz
from agentcore.boolenv import env_flag
from agentcore.scheduler.push import parse_target

logger = logging.getLogger(__name__)

CRON_DIR_ENV = "AGENT_CRON_DIR"
JOBS_FILENAME = "jobs.json"
STATE_FILENAME = "state.json"
_JOBS_KEY = "jobs"
# 出沙箱（H1）：绝不能指回 data/workspace 下——tests 的 workspace 纯净性守卫
# 钉住这一默认值
_DEFAULT_DIR = "data/cron"
_BACKUP_KEEP = 10
# id 允许 Unicode 词字符（中文等）：_slug 对中文 name 保留原词（docstring 自例
# 「每3小时用电用水报告」），旧 ASCII 正则会把无显式 id 的纯中文 job 全部拒掉
# （REVIEW-63f9444..858afcc M5，与 _slug 的承诺互相矛盾）。仍拒绝空格/标点/
# 控制字符，且必须以词字符开头（防纯连字符）。
_ID_RE = re.compile(r"^\w[\w-]{0,63}$")
_SUPPORTED_KINDS = {"agent_turn"}
_SUPPORTED_CHANNELS = {"onebot"}
_MSG_MAX = 2000
_TARGETS_MAX = 8


class JobsError(Exception):
    """配置文件层面的错误（坏 JSON / 顶层形态不对 / 落盘失败）。"""


@dataclass
class CronJob:
    id: str
    name: str
    enabled: bool
    cron: str
    message: str
    to: str
    # 多目标投递扩展：空列表表示旧版单目标 ``to``；非空时 ``to`` 为首目标，
    # 仅用于兼容旧读取方，执行与展示统一走 delivery_targets()。
    targets: list[str] = field(default_factory=list)
    channel: str = "onebot"
    tz: str | None = None
    delete_after_run: bool = False
    created_at_ms: int = 0
    # trusted（AC-cron-trusted）：到点轮次以 owner 的权限身份执行（perm_user_id
    # 只影响技能可见性/放行，会话键/预算/growth 隔离不变）。owner 由 /cron add
    # 写入当前 superuser QQ；两者任一缺失 → 按「非 trusted」执行（fail-closed，
    # 手改文件伪造 owner 无意义：能写 jobs.json 的人本就是服务器 root 级信任）。
    owner: str = ""
    trusted: bool = False
    # 运行态（sidecar 合并进来的，不落回 jobs.json）
    next_run_at_ms: int = 0
    # Web 一次性任务的绝对执行时刻；cron 表达式本身没有年份字段，靠它防止
    # 停机跨年后补跑上一年的一次性任务。
    once_at_ms: int = 0
    last_run_at_ms: int = 0
    last_status: str = ""
    # sidecar 的 body-free 逐目标执行摘要；不落回 jobs.json。
    last_run: dict = field(default_factory=dict)
    raw: dict = field(default_factory=dict)
    # 每次创建/重建生成的不可预测代次；revision 指针包含它，避免同一毫秒
    # 删除后以同 id 重建时得到相同指纹（旧删除确认仍被接受）。
    generation: str = ""

    def __post_init__(self) -> None:
        # 技能面会直接构造 CronJob；在这里统一收敛，避免 "false"/"disabled"
        # 等脏字符串在 CronJob 外被 bool() 成放权声明。
        self.trusted = env_flag("cron.trusted", self.trusted, False)

    def revision(self) -> str:
        """当前配置版本的稳定指纹；运行态变化不会使确认失效。

        ``createdAtMs`` 参与指纹，因此删除后用同一 id 重建即使配置完全相同，
        也不会复用旧确认。``updatedAtMs`` 不参与：保存别的任务会把所有任务的
        该字段重写，不应借此让无关确认失效。
        """
        raw = _dump_job(self, 0)
        raw.pop("updatedAtMs", None)
        text = json.dumps(
            raw, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def public(self) -> dict:
        """对外安全形态：不含任务正文，只给元数据与 body-free 运行摘要。"""
        return {
            "id": self.id,
            "name": self.name,
            "enabled": self.enabled,
            "cron": self.cron,
            "tz": self.tz,
            "channel": self.channel,
            "to": self.to,
            "targets": self.delivery_targets(),
            "delete_after_run": self.delete_after_run,
            "trusted": self.trusted,
            "owner": self.owner,
            "once_at_ms": self.once_at_ms,
            "revision": self.revision(),
            "message_len": len(self.message),
            "last_run_at_ms": self.last_run_at_ms,
            "last_status": self.last_status,
            "last_run": self.last_run,
            "next_run_at_ms": self.next_run_at_ms,
        }

    def delivery_targets(self) -> list[str]:
        """执行用目标列表；旧版单目标配置自动兼容为一个元素。"""
        return list(self.targets) if self.targets else [self.to]


# ---------------------------------------------------------------- 路径


def cron_dir() -> Path:
    """jobs.json 所在目录：env 显式值优先，空串/纯空白回落默认。"""
    raw = (os.getenv(CRON_DIR_ENV) or "").strip()
    return Path(raw or _DEFAULT_DIR)


def jobs_path() -> Path:
    return cron_dir() / JOBS_FILENAME


def state_path() -> Path:
    return cron_dir() / STATE_FILENAME


# ---------------------------------------------------------------- 解析


def _now_ms() -> int:
    return int(time.time() * 1000)


def _slug(text: str) -> str:
    """从 name 派生 id：保留 unicode 单词字符（中文名得到中文 id），其余折叠成
    连字符。纯 ASCII 旧实现会把「每3小时用电用水报告」削成 ``"3"``——合法但
    不可读，且多个中文任务会撞成同一个 id。空结果回落 ``"job"``。

    产出口径与 ``_ID_RE``（Unicode 词字符 + 连字符）一致：M5 修订前 _ID_RE 只认
    ASCII，纯中文 name 无显式 id 的 job 会被自己派生的 id 拒之门外。
    """
    s = re.sub(r"[^\w]+", "-", (text or "").strip(), flags=re.UNICODE).strip("-")
    return s[:48] or "job"


def _validate_job(raw: Any, index: int) -> tuple[CronJob | None, str | None]:
    """把一段原始配置解析成 CronJob；返回 (job, 错误原因)，二者恰有一个非 None。"""
    if not isinstance(raw, dict):
        return None, f"jobs[{index}] 不是对象"
    name = str(raw.get("name") or "").strip() or f"job-{index + 1}"
    jid = str(raw.get("id") or "").strip() or _slug(name)
    if not _ID_RE.match(jid):
        return (
            None,
            f"id 非法（64 位以内，字母/数字/下划线/连字符/中文等词字符）：{jid!r}",
        )
    # G（REVIEW 2026-11-02）：走 boolenv——旧手解把 "enabled": "disabled"
    # 这类脏值静默按**开**处理（jobs.json 是手写的主机配置，拼错就该响）。
    # 语义对齐：空串/缺省 = 开（与旧实现的 "" 分支一致）。
    enabled = env_flag(f"jobs[{index}].enabled", raw.get("enabled"), True)

    sched = raw.get("schedule")
    if not isinstance(sched, dict):
        return None, f"{name}: schedule 必须是对象"
    kind = str(sched.get("kind") or "cron").strip().lower()
    if kind != "cron":
        return None, f"{name}: schedule.kind 只支持 cron，实为 {kind!r}"
    cron = str(sched.get("expr") or "").strip()
    if not cron:
        return None, f"{name}: schedule.expr 不能为空"
    # 表达式合法性与执行侧同一判据（apscheduler 的 from_crontab）；时区与
    # 下次触发检查放在时区解析之后，避免非法 tz 静默回退进程时区（M18）。
    from apscheduler.triggers.cron import CronTrigger

    tz_raw = str(sched.get("tz") or "").strip()
    tz = tz_raw or None
    if tz:
        from zoneinfo import ZoneInfo

        try:
            zone = ZoneInfo(tz)
        except Exception:
            return None, f"{name}: schedule.tz 不是有效 IANA 时区：{tz!r}"
    else:
        zone = agent_tz.zoneinfo()
    try:
        trigger = CronTrigger.from_crontab(cron, timezone=zone)
    except Exception:
        return None, f"{name}: cron 无法解析：{cron!r}"
    # 「能解析」不等于「会有下次执行」：`0 0 30 2 *`（2 月 30 日）from_crontab
    # 成功，get_next_fire_time 却永远返回 None。这类 job 一旦放行，执行体算不出
    # nextRunAtMs（返 0），而 tick 的到点判断 `if next_run_at_ms and ...` 把 0 当
    # 「首次运行」——于是每 60s 跑一次完整 LLM 回合 + 投递，无限烧 token，且 job
    # 永远不会被标记 failed（评审遗留项）。装载期就拒掉，错误走现成的 per-job
    # errors 通道，由 AgentTurnRunner.tick 逐条告警。
    if trigger.get_next_fire_time(None, agent_tz.now().astimezone(zone)) is None:
        return None, f"{name}: cron 表达式永触发（不存在满足条件的日期）：{cron!r}"
    payload = raw.get("payload")
    if not isinstance(payload, dict):
        return None, f"{name}: payload 必须是对象"
    p_kind = str(payload.get("kind") or "").strip().lower()
    if p_kind not in _SUPPORTED_KINDS:
        return None, f"{name}: payload.kind 只支持 agent_turn，实为 {p_kind!r}"
    message = str(payload.get("message") or "")
    if not message.strip():
        return None, f"{name}: payload.message 不能为空"
    if len(message) > _MSG_MAX:
        return None, f"{name}: payload.message 过长（>{_MSG_MAX} 字）"
    channel = str(payload.get("channel") or "onebot").strip().lower()
    if channel not in _SUPPORTED_CHANNELS:
        return None, f"{name}: payload.channel 只支持 onebot，实为 {channel!r}"
    raw_targets = payload.get("targets")
    targets: list[str] = []
    if raw_targets is not None:
        if "to" in payload:
            return None, f"{name}: payload.to 与 payload.targets 不能同时出现"
        if not isinstance(raw_targets, list) or not (
            1 <= len(raw_targets) <= _TARGETS_MAX
        ):
            return None, f"{name}: payload.targets 必须为 1–{_TARGETS_MAX} 个目标的数组"
        for value in raw_targets:
            target = str(value or "").strip()
            parsed_target = parse_target(target)
            if parsed_target is None:
                return None, (
                    f"{name}: payload.targets 含非法目标（应为 group:<群号> / "
                    f"private:<QQ号>）：{target!r}"
                )
            canonical = f"{parsed_target[0]}:{parsed_target[1]}"
            if canonical not in targets:
                targets.append(canonical)
        to = targets[0]
    else:
        to = str(payload.get("to") or "").strip()
        if parse_target(to) is None:
            return None, (
                f"{name}: payload.to 非法（应为 group:<群号> / private:<QQ号>）：{to!r}"
            )
    # trusted/owner：轮次放权声明（语义见 CronJob 字段注释）。owner 缺失或
    # 非 ASCII 数字串 → 按「无 owner」处理，agent_turn 侧再叠加 trusted 判定。
    trusted = env_flag(f"jobs[{index}].trusted", raw.get("trusted", False), False)
    owner = str(raw.get("owner") or "").strip()
    if owner and not (owner.isascii() and owner.isdigit()):
        return None, f"{name}: owner 非法（应为纯数字 QQ 号）：{owner!r}"

    # L08：脏字符串 "false" 不能 bool() 成 True；与 enabled/trusted 同走 boolenv。
    delete_after_run = env_flag(
        f"jobs[{index}].deleteAfterRun", raw.get("deleteAfterRun", False), False
    )
    once_raw = raw.get("onceAtMs")
    if once_raw in (None, ""):
        once_at_ms = 0
    elif isinstance(once_raw, bool):
        return None, f"{name}: onceAtMs 必须是毫秒时间戳"
    else:
        try:
            once_at_ms = int(once_raw)
        except (TypeError, ValueError, OverflowError):
            return None, f"{name}: onceAtMs 必须是毫秒时间戳"
        if once_at_ms < 0 or once_at_ms > _MAX_TIMESTAMP_MS:
            return None, f"{name}: onceAtMs 超出可表示范围"

    # 显式注解 + 先取后判：内联三元会让 pyright 把 state 推成含 None 的联合。
    # OpenClaw 互拷进来的文件带着 state 字段：作运行态初值（缺省 next=0 即
    # 「加载后首个 tick 立即跑一次」），此后权威在 sidecar。
    raw_state = raw.get("state")
    state: dict = raw_state if isinstance(raw_state, dict) else {}
    job = CronJob(
        id=jid,
        name=name,
        enabled=enabled,
        cron=cron,
        tz=tz,
        message=message,
        channel=channel,
        to=to,
        targets=targets,
        delete_after_run=delete_after_run,
        created_at_ms=_as_ms(raw.get("createdAtMs")),
        owner=owner,
        trusted=trusted,
        next_run_at_ms=_as_ms(state.get("nextRunAtMs")),
        once_at_ms=once_at_ms,
        last_run_at_ms=_as_ms(state.get("lastRunAtMs")),
        last_status=str(state.get("lastStatus") or ""),
        raw=raw,
        generation=str(raw.get("generation") or ""),
    )
    return job, None


# 9999-12-31 23:59:59.999 UTC；超过它 datetime/timestamp 会抛 OverflowError。
_MAX_TIMESTAMP_MS = 253402300799999


def _as_ms(value: Any) -> int:
    try:
        out = int(value)
    except (TypeError, ValueError, OverflowError):
        return 0
    return max(0, min(_MAX_TIMESTAMP_MS, out))


def _cron_fires_at(cron: str, tz_name: str | None, ts_ms: int) -> bool:
    """判断 epoch ms 是否正好是 cron 在该时区的一次触发时刻。"""
    if ts_ms <= 0 or ts_ms > _MAX_TIMESTAMP_MS or ts_ms % 1000:
        return False
    from zoneinfo import ZoneInfo

    from apscheduler.triggers.cron import CronTrigger

    zone = ZoneInfo(tz_name) if tz_name else agent_tz.zoneinfo()
    try:
        trigger = CronTrigger.from_crontab(cron, timezone=zone)
    except Exception:
        return False
    instant = dt.datetime.fromtimestamp(ts_ms / 1000, zone)
    nxt = trigger.get_next_fire_time(None, instant - dt.timedelta(milliseconds=1))
    return nxt is not None and int(nxt.timestamp() * 1000) == ts_ms


def parse_jobs(data: Any) -> tuple[list[CronJob], list[str]]:
    """解析整个 jobs.json 的字典；返回 (jobs, 逐条错误原因)。

    坏条目**跳过并报告**，不让一个错 job 把其余 job 一起废掉（与 push 同口径）。
    """
    if not isinstance(data, dict):
        raise JobsError("jobs.json 顶层必须是对象")
    raw_jobs = data.get(_JOBS_KEY)
    if raw_jobs is None:
        return [], []
    if not isinstance(raw_jobs, list):
        raise JobsError("jobs 必须是数组")
    jobs: list[CronJob] = []
    errors: list[str] = []
    seen: set[str] = set()
    for i, raw in enumerate(raw_jobs):
        job, err = _validate_job(raw, i)
        # 判 None 而非只判 err：契约是「二者恰有一个非 None」，只判 err 时
        # pyright 无法把 job 收窄成非空。
        if job is None or err:
            errors.append(err or f"jobs[{i}] 解析失败")
            continue
        if job.id in seen:
            errors.append(f"id 重复：{job.id}")
            continue
        seen.add(job.id)
        jobs.append(job)
    return jobs, errors


# M9：jobs.json 的「load → 改 → save」临界区互斥锁（按文件路径分键：测试用临时
# 路径、生产用默认路径，互不干扰）。
#
# 为什么需要：``save`` 是**全量写**。两个「轮次」各 load 到 N 条、各改自己的、
# 先后 save，先落盘的条目被后者整体覆盖丢失——备份里找得回，但当场无告警。
# 写路径有三方：技能面（LLM 工具循环）、``/cron`` 命令面、OpenClaw 导入。
# 执行侧另有 ``agent_turn._run_lock``（只管执行，不管写）。
#
# 形态说明（重要）：用 **threading.Lock + 同步 with**，不是 asyncio.Lock——
# 调用方一半是同步函数（cron_admin），一半是异步函数（cron_skills），两类必须
# 互相排斥，只能取它们都认的锁。代价是一条硬约定：**临界区内不得 await**。
# 持锁期间 await 会阻塞整个事件循环，若被等的操作又要等这个循环 → 死锁。
# 当前六个临界区经 grep 确认零 await（这也意味着今天单 loop 上本就不可交错，
# 锁是把「不可交错」从巧合变成结构保证）；将来谁需要 await，先改成 asyncio 锁。
_LOCKS: dict[str, threading.Lock] = {}
_LOCKS_GUARD = threading.Lock()


def _lock_for(path: Path | None) -> threading.Lock:
    key = str((path or jobs_path()).resolve())
    with _LOCKS_GUARD:
        lock = _LOCKS.get(key)
        if lock is None:
            lock = threading.Lock()
            _LOCKS[key] = lock
        return lock


@contextmanager
def write_lock(path: Path | None = None):
    """包住 jobs.json 的 load→改→save（M9）。临界区内**不得 await**，见 _LOCKS 注释。"""
    with _lock_for(path):
        yield


def _load_state(path: Path | None = None) -> dict[str, dict]:
    """读 sidecar 运行态；仅缺失返回空 dict。

    损坏/不可读必须 fail-closed：把损坏状态当成 ``{}`` 会让所有 enabled 任务的
    nextRunAtMs 归零，并在下一个 tick 立即以（可能 trusted 的）身份执行。
    """
    p = path or state_path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, json.JSONDecodeError) as exc:
        raise JobsError(f"cron 运行态 {p} 读取失败：{type(exc).__name__}") from exc
    if not isinstance(data, dict):
        raise JobsError(f"cron 运行态 {p} 顶层必须是对象")
    return data


def _normalize_last_run(raw: Any) -> dict:
    """重启/读取时把 write-ahead 的中间态收敛为终态。

    ``pending`` 表示尚未尝试投递，``sending`` 表示发送结果未确认；进程崩溃后
    两者都不能自动续发。这里只在内存中归一化，不改写 sidecar，以便审计保留
    崩溃窗口原状。
    """
    if not isinstance(raw, dict):
        return {}
    out = dict(raw)
    if out.get("status") != "running":
        return out
    targets = out.get("targets")
    if not isinstance(targets, dict):
        return out
    normalized: dict[str, dict] = {}
    for target, entry in targets.items():
        state = dict(entry) if isinstance(entry, dict) else {"status": "not_attempted"}
        if state.get("status") == "pending":
            state["status"] = "not_attempted"
            state["errorType"] = "restart_not_attempted"
        elif state.get("status") == "sending":
            state["status"] = "uncertain"
            state["errorType"] = "restart_uncertain"
        normalized[str(target)] = state
    statuses = [state.get("status") for state in normalized.values()]
    sent = statuses.count("sent")
    if sent and sent == len(statuses):
        out["status"] = "ok"
    elif sent:
        out["status"] = "partial"
    elif "uncertain" in statuses:
        out["status"] = "uncertain"
    else:
        out["status"] = "failed"
    out["targets"] = normalized
    return out


def load(path: Path | None = None) -> tuple[list[CronJob], list[str]]:
    """读 jobs.json 并合并 sidecar 运行态；文件缺失返回 ([], [])（全新部署正常态）。"""
    p = path or jobs_path()
    try:
        text = p.read_text(encoding="utf-8")
    except FileNotFoundError:
        return [], []
    except OSError as e:
        raise JobsError(f"读不到 {p}: {type(e).__name__}") from e
    try:
        data = json.loads(text)
    except json.JSONDecodeError as e:
        raise JobsError(f"{p} 不是合法 JSON: {e}") from e
    jobs, errors = parse_jobs(data)
    state = _load_state(p.parent / STATE_FILENAME if path else None)
    for job in jobs:
        ent = state.get(job.id)
        if isinstance(ent, dict):
            job.next_run_at_ms = _as_ms(ent.get("nextRunAtMs")) or job.next_run_at_ms
            job.last_run_at_ms = _as_ms(ent.get("lastRunAtMs")) or job.last_run_at_ms
            job.last_status = str(ent.get("lastStatus") or job.last_status)
            last_run = _normalize_last_run(ent.get("lastRun"))
            if last_run:
                job.last_run = last_run
                if job.last_status == "running":
                    job.last_status = str(last_run.get("status") or "failed")
    return jobs, errors


# ---------------------------------------------------------------- 落盘


def _atomic_write(path: Path, text: str) -> None:
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0)
    tmp = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        fd = os.open(tmp, flags, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, 0o600)
        os.replace(tmp, path)
    except OSError as exc:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise JobsError(f"写入 {path} 失败：{type(exc).__name__}") from exc
    except Exception:
        tmp.unlink(missing_ok=True)
        raise


def _copy2_0600(src: Path, dst: Path) -> None:
    """复制备份时创建即 0600，避免 copy2 先按 umask 落 0644 的窗口。"""
    try:
        fd = os.open(
            dst,
            os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0),
            0o600,
        )
        try:
            if hasattr(os, "fchmod"):
                os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
        shutil.copy2(src, dst)
        os.chmod(dst, 0o600)
    except OSError as exc:
        raise JobsError(f"备份 {src} 到 {dst} 失败：{type(exc).__name__}") from exc


def _dump_job(job: CronJob, now_ms: int) -> dict:
    """导出回 OpenClaw 形态（字段名一致，两边互拷）——**纯配置，不含 state**
    （运行态在 sidecar；互拷方文件里的 state 字段导入时已作初值）。"""
    return {
        "id": job.id,
        "name": job.name,
        "enabled": job.enabled,
        # owner/trusted：AC-cron-trusted 的放权声明，落盘不能丢——否则
        # /cron on 等任意一次 save 会把全部 job 的 trusted 静默抹掉
        **({"owner": job.owner} if job.owner else {}),
        "trusted": job.trusted,
        "schedule": {
            "kind": "cron",
            "expr": job.cron,
            **({"tz": job.tz} if job.tz else {}),
        },
        "payload": {
            "kind": "agent_turn",
            "message": job.message,
            "channel": job.channel,
            # 多目标是本仓库扩展；单目标继续写 OpenClaw 兼容的 to。
            **({"targets": job.targets} if job.targets else {"to": job.to}),
        },
        "createdAtMs": job.created_at_ms or now_ms,
        "updatedAtMs": now_ms,
        "deleteAfterRun": job.delete_after_run,
        **({"onceAtMs": job.once_at_ms} if job.once_at_ms else {}),
        **({"generation": job.generation} if job.generation else {}),
    }


def save(jobs: list[CronJob], path: Path | None = None) -> None:
    """把 jobs 列表写回 jobs.json（纯配置；原子 + 0600 + 写后重读校验 + 改前备份）。

    刻意全量写：jobs 的权威形态就是整个数组，文件小（几条到几十条），增量补丁
    要处理数组下标漂移，复杂度不值。顶层其余键（用户在文件里的 `_说明` 备注、
    OpenClaw 后续版本的新字段）原样保留。
    """
    p = path or jobs_path()
    if p.is_symlink():
        raise JobsError("jobs_file_is_symlink")
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        raise JobsError(f"创建 cron 目录失败：{type(e).__name__}") from e
    now = _now_ms()
    try:
        current = json.loads(p.read_text(encoding="utf-8"))
        if not isinstance(current, dict):
            raise JobsError("jobs_json_not_object")
        _, errors = parse_jobs(current)
        if errors:
            raise JobsError("cron 配置存在无效条目，禁止覆盖，请先修复 jobs.json")
    except FileNotFoundError:
        current = {}
    except json.JSONDecodeError as e:
        raise JobsError(f"jobs_json_invalid: {type(e).__name__}") from e
    except OSError as e:
        raise JobsError(f"读取 {p} 失败：{type(e).__name__}") from e
    # M19：新建/重建必须拥有独立 generation；legacy 条目首次保存时补发。
    for job in jobs:
        if not job.generation:
            job.generation = uuid.uuid4().hex
    payload = dict(current)
    payload["version"] = current.get("version", 1)
    payload[_JOBS_KEY] = [_dump_job(j, now) for j in jobs]
    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"

    backup = None
    try:
        if p.exists():
            bdir = p.parent / "backups"
            bdir.mkdir(parents=True, exist_ok=True)
            stamp = time.strftime("%Y%m%d-%H%M%S") + f"-{time.time_ns() % 10**6:06d}"
            backup = bdir / f"{p.name}.{stamp}.bak"
            _copy2_0600(p, backup)
            for old in sorted(bdir.glob(f"{p.name}.*.bak"))[:-_BACKUP_KEEP]:
                old.unlink(missing_ok=True)
    except OSError as e:
        raise JobsError(f"备份 cron 配置失败：{type(e).__name__}") from e

    try:
        _atomic_write(p, text)
    except OSError as e:
        raise JobsError(f"写入 {p} 失败：{type(e).__name__}") from e
    # 写后重读校验：落盘内容必须能被原样读回（防半截文件/序列化丢字段）
    try:
        check, errs = parse_jobs(json.loads(p.read_text(encoding="utf-8")))
        assert not errs, errs
    except Exception:
        try:
            if backup is not None:
                _copy2_0600(backup, p)
            else:
                p.unlink(missing_ok=True)
        except Exception:
            logger.warning("回滚 cron 配置失败", exc_info=True)
        raise JobsError("jobs_verify_failed_rolled_back") from None
    if [j.id for j in check] != [j.id for j in jobs]:
        try:
            if backup is not None:
                _copy2_0600(backup, p)
        except Exception:
            logger.warning("回滚 cron 配置失败", exc_info=True)
        raise JobsError("jobs_verify_failed_rolled_back")
    _prune_orphan_state(p, {j.id for j in jobs})
    logger.info("cron jobs saved: %d jobs", len(jobs))


def _prune_orphan_state(path: Path, live_ids: set[str]) -> None:
    """M19：jobs.json 不再包含的 id 从 sidecar 移除，避免同名重建继承旧状态。"""
    sp = path.parent / STATE_FILENAME
    try:
        data = _load_state(sp)
    except JobsError:
        logger.warning("cron 运行态不可读，跳过孤儿清理：%s", sp)
        return
    if not isinstance(data, dict):
        return
    kept = {key: value for key, value in data.items() if key in live_ids}
    if len(kept) == len(data):
        return
    try:
        _atomic_write(sp, json.dumps(kept, ensure_ascii=False, indent=2) + "\n")
    except (JobsError, OSError):
        logger.warning("cron 孤儿运行态清理失败：%s", sp, exc_info=True)


def remove_state(job_id: str, path: Path | None = None) -> None:
    """显式移除单个 job 的 sidecar 运行态（删除任务时调用）。"""
    sp = (path.parent / STATE_FILENAME) if path else state_path()
    try:
        data = _load_state(sp)
    except JobsError:
        logger.warning("cron 运行态不可读，跳过移除 %s：%s", job_id, sp)
        return
    if job_id not in data:
        return
    data.pop(job_id, None)
    try:
        _atomic_write(sp, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    except (JobsError, OSError):
        logger.warning("cron 运行态移除 %s 失败：%s", job_id, sp, exc_info=True)


def set_next_run(
    job_id: str,
    next_run_ms: int,
    path: Path | None = None,
    *,
    strict: bool = False,
) -> None:
    """只设置 sidecar 的 ``nextRunAtMs``（新建/编辑任务后避免 tick 立即跑一次）。

    与 :func:`update_state` 的区别：不动 ``lastRunAtMs`` / ``lastStatus``——
    Web 保存任务不是一次执行，不能把「上次运行」显示成现在。默认失败只告警，
    与状态回写同口径；启用任务走 ``strict=True``：下次时间写不进去就不能把
    ``enabled`` 落成 true，否则下一个 tick 会把 0 当成立即执行。
    """
    try:
        sp = (path.parent / STATE_FILENAME) if path else state_path()
        data = _load_state(sp)
        ent = dict(data.get(job_id) or {})
        ent["nextRunAtMs"] = int(next_run_ms)
        data[job_id] = ent
        sp.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(sp, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    except Exception as exc:
        if strict:
            if isinstance(exc, OSError):
                raise JobsError(f"cron 运行态写入失败：{type(exc).__name__}") from exc
            raise
        logger.warning("cron job %s 下次时间回写失败", job_id, exc_info=True)


def _next_fire_ms(job: CronJob, now_ms: int) -> int:
    """启用时计算未来的下一次触发时刻；永触发/过期一次性任务拒绝启用。"""
    if job.delete_after_run and job.once_at_ms:
        if job.once_at_ms <= now_ms:
            raise JobsError(f"一次性任务 {job.id} 已过期，不能启用")
        return job.once_at_ms

    from zoneinfo import ZoneInfo

    zone = agent_tz.zoneinfo()
    if job.tz:
        try:
            zone = ZoneInfo(job.tz)
        except Exception as e:
            raise JobsError(f"任务 {job.id} 的时区非法：{job.tz!r}") from e
    try:
        from apscheduler.triggers.cron import CronTrigger

        trigger = CronTrigger.from_crontab(job.cron, timezone=zone)
        base = dt.datetime.fromtimestamp(now_ms / 1000, tz=zone)
        nxt = trigger.get_next_fire_time(None, base)
    except Exception as e:
        raise JobsError(f"任务 {job.id} 的 cron 表达式无法解析：{job.cron!r}") from e
    if nxt is None:
        raise JobsError(f"任务 {job.id} 的 cron 表达式没有下一次触发时间")
    return int(nxt.timestamp() * 1000)


def set_enabled(
    job_id: str,
    enabled: bool,
    path: Path | None = None,
    *,
    expected_revision: str | None = None,
) -> CronJob:
    """启停任务；启用时先写未来的 ``nextRunAtMs``，再落盘 ``enabled=true``。

    这样 ``/cron on``、Web 启用与后续 LLM 更新共用同一语义：启用不是“试跑”，
    不会因为 sidecar 缺省或已过期而在下一个 tick 立即执行一轮真实 LLM/工具。
    一次性任务过期直接拒绝；sidecar 写入失败时保持原停用状态（fail-closed）。
    """
    p = path or jobs_path()
    with write_lock(p):
        jobs, errors = load(p)
        if errors:
            raise JobsError(
                "jobs 配置存在无效条目，已禁止写入；请先修复 jobs.json："
                + "；".join(errors[:3])
            )
        hit = next((j for j in jobs if j.id == job_id), None)
        if hit is None:
            raise JobsError(f"没有 id 为 {job_id} 的任务")
        if expected_revision is not None and hit.revision() != expected_revision:
            raise JobsError("stale_revision")
        if enabled:
            next_ms = _next_fire_ms(hit, _now_ms())
            try:
                # 先写 sidecar 再开 enabled：写失败时任务仍保持停用。
                set_next_run(job_id, next_ms, p, strict=True)
            except Exception as e:
                raise JobsError(
                    f"任务 {job_id} 下次时间写入失败：{type(e).__name__}"
                ) from e
        hit.enabled = enabled
        save(jobs, p)
        return hit


def update_state(
    job_id: str,
    *,
    status: str,
    next_run_ms: int | None = 0,
    path: Path | None = None,
    last_run: dict | None = None,
    strict: bool = False,
) -> None:
    """执行体回写某条 job 的运行状态到 **sidecar**（M4：不触碰 jobs.json）。

    ``path`` 与 :func:`load`/:func:`save` 同参数名，测试必须显式传入——否则会
    写到真实 state.json。``next_run_ms=None`` 表示保留 sidecar 里的下次时间，
    供运行中的旧快照在配置已被更新时只回写 last status。``last_run`` 是
    body-free 的逐目标执行摘要，与标量状态合并保存。执行前 write-ahead 用
    ``strict=True``：状态写不进去就不能开始真实执行；普通结束回写仍只告警。

    并发前提（线1-L4，REVIEW-6867995..e079b8d）：本函数对 sidecar 是**无锁**
    read-modify-write，今天安全靠「单事件循环 + run_job 的 _run_lock 串行」
    这层巧合——多线程化调度前必须先给 sidecar 上锁，否则会重蹈 jobs.json M9
    的丢条目形态（真线程仿真已复现两 job 只剩一条）。
    """
    try:
        sp = (path.parent / STATE_FILENAME) if path else state_path()
        data = _load_state(sp)
        ent = dict(data.get(job_id) or {})
        ent["lastRunAtMs"] = _now_ms()
        ent["lastStatus"] = status
        # None = 保留配置更新刚写好的下次时间；运行中的旧快照不能把它覆盖掉。
        ent["nextRunAtMs"] = (
            ent.get("nextRunAtMs", 0) if next_run_ms is None else int(next_run_ms)
        )
        if last_run is not None:
            ent["lastRun"] = last_run
        data[job_id] = ent
        sp.parent.mkdir(parents=True, exist_ok=True)
        _atomic_write(sp, json.dumps(data, ensure_ascii=False, indent=2) + "\n")
    except Exception as exc:
        if strict:
            if isinstance(exc, OSError):
                raise JobsError(f"cron 运行态写入失败：{type(exc).__name__}") from exc
            raise
        logger.warning("cron job %s 状态回写失败", job_id, exc_info=True)
