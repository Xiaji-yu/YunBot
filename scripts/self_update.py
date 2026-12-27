#!/usr/bin/env python
"""生产自更新：拉 main → 同步依赖 → 重启 → 校验 → 失败自动回滚。

由 ``/update`` 通过 ``systemd-run --user`` 拉起，所以它**不在**
``yunbot.service`` 的 cgroup 里——服务重启时 systemd 清理的是服务的 cgroup，
脚本不会被一起杀掉，回滚才有执行者（``start_new_session=True`` 不够：那只换会话，
换不了 cgroup）。

只做四类固定动作，全部走 argv、不经 shell：

1. ``git fetch / merge --ff-only / reset --hard``
2. ``uv sync --locked``（拒绝退回 pip，否则等于绕过 uv.lock）
3. ``os.kill(主进程, SIGTERM)``——SIGTERM 会让 uvicorn 走优雅停机，
   进而触发 ``lifecycle.shutdown_agent``（scheduler → debounce flush → aclose）
4. 读写 ``data/state/*.json``（boot marker / update 状态）

安全边界：

- 必须 ``AGENT_UPDATE_OK=1``（生产 unit 注入；dev 目录没有）——禁止在开发目录
  或手工前台启动的实例里误触发；
- 分支写死 ``main``，不接受任何外部传入的 ref；
- 工作树必须干净：这是 ``merge --ff-only`` 能成立的前提，也证明更新只动代码；
- 回滚只 reset 到脚本自己记录的 ``prev``，不接受外部指定目标。
"""

from __future__ import annotations

import argparse
import errno
import json
import math
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.parse
from pathlib import Path

try:  # pragma: no cover - Windows 无 fcntl，走 msvcrt 兜底
    import fcntl
except ImportError:  # pragma: no cover
    fcntl = None  # type: ignore[assignment]

try:  # pragma: no cover
    import msvcrt
except ImportError:  # pragma: no cover
    msvcrt = None  # type: ignore[assignment]

BRANCH = "main"
REMOTE = "origin"
# 与 scripts/deploy.py 的 UNIT_NAME 一致；升级期回退探测改名前的旧 unit。
UNIT = "yunbot"
UNIT_CANDIDATES = (UNIT, "agent-demo")
BOOT_TIMEOUT = 90.0
POLL_INTERVAL = 1.0
# 健康心跳默认 5s 才采样一次，且 boot marker 早于 OneBot 连接；稳定窗开始前
# 至少留一个启动宽限期。探测使用固定超时，避免末次探测被剩余窗口压到 0.1s。
_HEALTH_STARTUP_GRACE_SEC = 30.0
_HEALTH_PROBE_TIMEOUT = 10.0
# GitHub check-runs 默认只回 30 条；不翻页会让「第 31 条起的失败」漏检。
_CHECKS_PER_PAGE = 100
_CHECKS_MAX_PAGES = 20
MIN_FREE_BYTES = 2 * 1024**3
_ROLLBACK_TAIL = 800
# 运行态目录：bot 会往里写（`SkillInstaller` 装技能、渲染产物、日志…），
# 这些改动是正常现象，不该把更新永久挡住。gitignore 覆盖的路径本来就不出现在
# status 里；这里处理的是**被跟踪**的 data/ 文件（字体、示例技能、kb 样例）。
# 真正的边界是下一条：只要本次上游没改同名文件，`merge --ff-only` 就能安全跳过它们。
RUNTIME_PREFIXES = ("data/", "agentcore/personas/")

ROOT = Path(__file__).resolve().parent.parent
STATE_DIR = ROOT / "data" / "state"
UPDATE_STATE = STATE_DIR / "update.json"
BOOT_STATE = STATE_DIR / "boot.json"
LOCK_FILE = STATE_DIR / "update.lock"
LOG_FILE = ROOT / "data" / "logs" / "update.log"


# ---------------------------------------------------------------- 基础设施


def project_version() -> str:
    """读取当前 checkout 的包版本；供成功回执显示目标版本。

    只在 merge 之后读取，确保拿到的是新代码的 pyproject。读取失败不阻断更新，
    回执侧会退回旧文案。
    """
    try:
        with (ROOT / "pyproject.toml").open("rb") as fh:
            value = tomllib.load(fh).get("project", {}).get("version")
        return str(value).strip() if value else ""
    except Exception:
        return ""


def log(msg: str) -> None:
    line = f"[{time.strftime('%F %T')}] {msg}"
    print(line, flush=True)
    try:
        LOG_FILE.parent.mkdir(parents=True, exist_ok=True)
        with LOG_FILE.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


def _run(
    argv: list[str],
    *,
    cwd: Path | None = None,
    timeout: float = 120.0,
    env: dict[str, str] | None = None,
    decode_errors: str = "strict",
) -> subprocess.CompletedProcess[str]:
    try:
        return subprocess.run(
            argv,
            cwd=str(cwd) if cwd else None,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors=decode_errors,
            timeout=timeout,
            check=False,
            env=env,
        )
    except Exception as exc:  # 超时/找不到可执行文件都按失败返回
        return subprocess.CompletedProcess(
            argv, 127, "", f"{type(exc).__name__}: {exc}"
        )


def git(
    *args: str, timeout: float = 60.0, decode_errors: str = "strict"
) -> subprocess.CompletedProcess[str]:
    return _run(
        ["git", "-C", str(ROOT), *args], timeout=timeout, decode_errors=decode_errors
    )


def find_uv() -> str | None:
    """显式按候选找 uv：systemd 用户单元的 PATH 可能不含 ~/.local/bin。"""
    for cand in (
        shutil.which("uv"),
        str(Path.home() / ".local" / "bin" / "uv"),
        "/usr/local/bin/uv",
        "/usr/bin/uv",
    ):
        if cand and Path(cand).is_file():
            return cand
    return None


# 终态集合（与 bot 侧 update_cmd._TERMINAL 一致）。写这些状态时自动补
# finished_at——bot 侧的 stale 判定（M2：判据从 started_at 改成终态落盘时刻）
# 与 /update status 展示都读它，漏一处就回到「慢更新永远无回执」。
TERMINAL_STATUSES = {
    "up_to_date",
    "refused",
    "failed",
    "rolled_back",
    "ok",
    "unhealthy",
}


def write_state(payload: dict) -> None:
    """原子写更新状态；失败只记日志（回执缺失不该让更新本身失败）。"""
    if payload.get("status") in TERMINAL_STATUSES:
        payload.setdefault("finished_at", time.time())
    try:
        STATE_DIR.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=str(STATE_DIR), prefix=".update-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, ensure_ascii=False)
        os.chmod(tmp, 0o600)
        os.replace(tmp, UPDATE_STATE)
    except Exception:
        log(f"write_state failed: {payload.get('status')}")


def _pid_runs_this_checkout(pid: int) -> bool:
    """这个 PID 的 cmdline 是否就是**本 checkout** 的 bot.py。

    M1（2026-11 评审）：只按单元名取 MainPID 会拿到错误服务的 PID——同机可能
    残留同名 unit（旧部署 / 另一种形态的残留），对它发 SIGTERM 是无妄之灾。
    按 cmdline 校验归属，顺带把「system 总线取到 user 单元 PID」这类错配挡在外面。
    读不到 /proc（非 Linux / 进程已退）时验不了归属就不采信。

    M3（REVIEW-6867995..e079b8d）：判据从「裸子串」收紧为「按 argv 解出脚本
    路径、realpath 后必须就是本 checkout 的 bot.py」——``yunbot.bak`` /
    ``yunbot2`` 这类**路径前缀重叠**的残留 checkout，cmdline 同样含
    ``bot.py`` 与 ROOT 子串，裸子串匹配会误采信并杀掉旧部署的进程。相对路径
    （deploy.py 生成的 ExecStart 形态）按 /proc/<pid>/cwd 解析；cwd 读不到就
    验不了归属，不采信。
    """
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return False
    root_real = ROOT.resolve()
    for arg in raw.split(b"\0"):
        s = arg.decode("utf-8", "replace")
        if not s or os.path.basename(s) != "bot.py":
            continue
        if os.path.isabs(s):
            candidate = s
        else:
            try:
                cwd = os.readlink(f"/proc/{pid}/cwd")
            except OSError:
                return False
            candidate = str(Path(cwd) / s)
        if Path(candidate).resolve() == root_real / "bot.py":
            return True
    return False


def main_pid() -> int | None:
    """unit 的 MainPID：**system 总线优先，其次 user 总线**（M1）。

    ``deploy.py --user`` 把 unit 装在用户管理器里，原实现只查 system 总线，
    于是 user_mode 下 /update 会一路拉代码、同步依赖，直到 ``_restart_and_wait``
    才发现拿不到 PID——代码已 merge 才失败，再 ``reset --hard`` 滚回去，
    「白拉代码 + 白同步两遍依赖」。preflight 现在会在 fetch **之前**探测这一项。
    """
    for bus in ((), ("--user",)):
        for unit in UNIT_CANDIDATES:
            proc = _run(
                ["systemctl", *bus, "show", "-p", "MainPID", "--value", unit],
                timeout=10,
            )
            raw = proc.stdout.strip()
            if raw.isdigit() and int(raw) > 0:
                pid = int(raw)
                if _pid_runs_this_checkout(pid):
                    return pid
                # 取到 PID 但 cmdline 不属于本 checkout：疑似同名残留 unit。继续找
                # 下一条总线/旧 unit；都没有归属正确的 PID 就返回 None，由调用方拒绝——
                # 宁可拒绝更新，也不要 SIGTERM 一个无关服务。
    return None


def read_boot(path: Path | None = None) -> dict:
    try:
        return json.loads((path or BOOT_STATE).read_text(encoding="utf-8"))
    except Exception:
        return {}


def read_state() -> dict:
    try:
        return json.loads(UPDATE_STATE.read_text(encoding="utf-8"))
    except Exception:
        return {}


def porcelain_paths(text: str) -> list[str]:
    """从 ``git status --porcelain`` 的输出里取路径（兼容重命名与引号）。"""
    paths: list[str] = []
    for line in str(text or "").splitlines():
        if len(line) < 4:
            continue
        rest = line[3:].strip()
        if " -> " in rest:  # 重命名：取新路径
            rest = rest.split(" -> ", 1)[1]
        paths.append(rest.strip().strip('"'))
    return paths


def blocking_dirty(paths: list[str]) -> list[str]:
    """真正该拒绝的改动：只放过运行态目录，代码/配置/脚本一律不放。"""
    return [p for p in paths if not p.startswith(RUNTIME_PREFIXES)]


def conflicts_with_incoming(dirty: list[str], incoming: list[str]) -> list[str]:
    """运行态改动与本次上游改动的交集——有交集就不能 merge。"""
    return sorted(set(dirty) & set(incoming))


def dirty_paths() -> list[str]:
    proc = git("-c", "core.quotepath=false", "status", "--porcelain")
    return porcelain_paths(proc.stdout)


def acquire_lock():
    """独占更新锁；已有更新在跑时返回 None（不做排队）。"""
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    handle = LOCK_FILE.open("a+")
    try:
        if fcntl is not None:
            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        elif msvcrt is not None:  # pragma: no cover - Windows
            handle.seek(0)
            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:  # pragma: no cover
            raise OSError(errno.ENOSYS, "no file lock backend")
    except OSError:
        handle.close()
        return None
    return handle


# ---------------------------------------------------------------- 纯逻辑（可单测）


def preflight(env: dict[str, str] | None = None) -> tuple[bool, str]:
    """更新前检查；返回 (是否可继续, 原因)。"""
    env = os.environ if env is None else env
    if (env.get("AGENT_UPDATE_OK") or "").strip() != "1":
        return False, "AGENT_UPDATE_OK 未设置：当前不是生产方式启动的进程，拒绝更新"
    # M1：重启目标必须在动手**之前**就位。原来这一项只由 _restart_and_wait 在
    # fetch/merge/uv sync 全部跑完之后才暴露——user_mode 部署下那时代码已经
    # merge 了，只能 reset --hard 滚回去。提前到 preflight，失败即拒绝。
    if main_pid() is None:
        return False, (
            "拿不到可重启的 systemd 主进程号（unit 需在 system 或用户总线上可见，"
            "且进程 cmdline 属于本 checkout）——拒绝在改代码之后才发现无法重启"
        )
    if not (ROOT / ".git").exists():
        return False, f"{ROOT} 不是 git 仓库（更新只支持源码部署）"
    branch = git("rev-parse", "--abbrev-ref", "HEAD").stdout.strip()
    if branch != BRANCH:
        return False, f"当前分支是 {branch or '?'}，生产只允许 {BRANCH}"
    dirty = blocking_dirty(dirty_paths())
    if dirty:
        return (
            False,
            "工作树有改动（只允许 data/ 与人格目录），拒绝更新：\n"
            + "\n".join(dirty[:10]),
        )
    if not (ROOT / ".venv" / "bin" / "python").is_file():
        return False, ".venv 不存在（更新不会替你造 venv）"
    try:
        free = shutil.disk_usage(ROOT).free
    except OSError:
        free = 0
    if free < MIN_FREE_BYTES:
        return False, f"磁盘剩余不足 2G（{free // 1024**2} MB）"
    if find_uv() is None:
        return False, "找不到 uv：拒绝退回 pip（会绕过 uv.lock）"
    return True, "ok"


def _repo_slug() -> str | None:
    proc = git("remote", "get-url", REMOTE)
    if proc.returncode != 0:
        return None
    url = proc.stdout.strip()
    if url.startswith("git@"):
        path = url.split(":", 1)[1] if ":" in url else ""
    else:
        path = urllib.parse.urlsplit(url).path.lstrip("/")
    slug = path.removesuffix(".git").strip("/")
    return slug if slug.count("/") == 1 else None


def ci_checks_passed(target_sha: str, repo_slug: str | None = None) -> tuple[bool, str]:
    """目标 SHA 的 GitHub Checks 必须全部完成且成功；查询失败默认拒绝。"""
    slug = repo_slug or _repo_slug()
    if not slug:
        return False, "无法解析 origin 仓库名，拒绝跳过 CI 门禁"
    runs: list[dict] = []
    for page in range(1, _CHECKS_MAX_PAGES + 1):
        proc = _run(
            [
                "gh",
                "api",
                f"repos/{slug}/commits/{target_sha}/check-runs"
                f"?per_page={_CHECKS_PER_PAGE}&page={page}",
            ],
            timeout=30,
        )
        if proc.returncode != 0:
            detail = (proc.stderr or proc.stdout).strip()[:200]
            if proc.returncode == 127 or "FileNotFoundError" in detail:
                cause = "找不到 gh 命令（CI 门禁靠它查 GitHub Checks）"
            else:
                cause = "gh 未登录或 api.github.com 不可达（国内服务器常见）"
            return False, (
                f"GitHub CI/Checks 查询失败：{cause}。"
                "处置：① 装好并登录 gh（gh auth login）后重试；"
                "② 明确接受「更新的是未经 CI 验证的提交」后跳过门禁——"
                "脚本加 --skip-ci-check，或给 /update 所在的 systemd unit 加 "
                "Environment=AGENT_UPDATE_SKIP_CI_CHECK=1。"
                f"原始报错：{detail}"
            )
        try:
            batch = json.loads(proc.stdout).get("check_runs") or []
        except (ValueError, AttributeError) as exc:
            return False, f"GitHub Checks 响应无法解析：{type(exc).__name__}"
        runs.extend(batch)
        if len(batch) < _CHECKS_PER_PAGE:
            break
    else:
        return False, (
            f"GitHub Checks 分页超过 {_CHECKS_MAX_PAGES} 页上限，"
            "无法确认全部检查结果，拒绝更新"
        )
    if not runs:
        return False, "目标 SHA 没有任何 GitHub Checks，拒绝更新"
    bad = [
        f"{r.get('name', '?')}:{r.get('status')}/{r.get('conclusion')}"
        for r in runs
        if r.get("status") != "completed"
        or r.get("conclusion") not in {"success", "skipped", "neutral"}
    ]
    if bad:
        return False, "目标 SHA 的 CI/Checks 尚未全部成功：" + ", ".join(bad[:10])
    if not any(r.get("conclusion") == "success" for r in runs):
        return False, "目标 SHA 没有任何成功完成的 GitHub Check，拒绝更新"
    return True, ""


def boot_ready(
    target_sha: str,
    old_pid: int,
    *,
    timeout: float = BOOT_TIMEOUT,
    poll: float = POLL_INTERVAL,
    path: Path | None = None,
    clock=time.time,
    sleep=time.sleep,
) -> bool:
    """新进程是否真的起来了：pid 变了 **且** 跑的是目标提交。"""
    deadline = clock() + timeout
    while clock() < deadline:
        data = read_boot(path)
        pid = int(data.get("pid") or 0)
        sha = str(data.get("sha") or "")
        if pid and pid != old_pid and sha == target_sha:
            return True
        sleep(poll)
    return False


# ---------------------------------------------------------------- 动作


def _sync_and_smoke() -> tuple[bool, str]:
    uv = find_uv()
    if uv is None:
        return False, "找不到 uv"
    proc = _run([uv, "sync", "--locked", "--no-progress"], timeout=900)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip()[-_ROLLBACK_TAIL:]
        return False, f"uv sync 失败：{tail}"
    py = ROOT / ".venv" / "bin" / "python"
    proc = _run([str(py), "-c", "import bot"], timeout=180)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip()[-_ROLLBACK_TAIL:]
        return False, f"import bot 失败：{tail}"
    return True, ""


def _health_stable_sec() -> float:
    """重启后的健康连续稳定秒数；0 = 只等 boot marker（受控诊断）。"""
    raw = (os.getenv("AGENT_UPDATE_HEALTH_STABLE_SEC") or "").strip()
    if not raw:
        return 30.0
    try:
        value = float(raw)
    except ValueError:
        return 30.0
    if not math.isfinite(value):
        return 30.0
    return max(0.0, value)


def _health_probe(target_sha: str, timeout: float = 10.0) -> tuple[bool, str]:
    """调用本 checkout 的 health_check；失败输出已脱敏，可直接写进状态。"""
    proc = _run(
        [
            sys.executable,
            str(ROOT / "scripts" / "health_check.py"),
            "--expected-sha",
            target_sha,
        ],
        timeout=timeout,
    )
    if proc.returncode == 0:
        return True, ""
    detail = (proc.stderr or proc.stdout).strip()[-_ROLLBACK_TAIL:]
    return False, f"健康检查失败：{detail or f'exit {proc.returncode}'}"


def _wait_health_stable(
    target_sha: str,
    *,
    stable_sec: float | None = None,
    clock=time.monotonic,
    sleep=time.sleep,
    probe=_health_probe,
) -> tuple[bool, str]:
    """等待首次健康样本，再要求连续 ``stable_sec`` 秒每次探测都健康。

    启动宽限期与稳定窗分开计时：boot marker 写入后 OneBot 可能尚未连接，
    健康心跳也可能要等第一个采样周期。探测耗时用固定超时，不挤占稳定窗。
    """
    wanted = _health_stable_sec() if stable_sec is None else max(0.0, stable_sec)
    if wanted <= 0:
        return True, ""
    startup_grace = max(_HEALTH_STARTUP_GRACE_SEC, wanted)
    deadline = clock() + startup_grace + wanted
    stable_since: float | None = None
    last_reason = ""
    while True:
        ok, reason = probe(target_sha, timeout=_HEALTH_PROBE_TIMEOUT)
        now = clock()
        if ok:
            if stable_since is None:
                stable_since = now
            elif now - stable_since >= wanted:
                return True, ""
        else:
            stable_since = None
            last_reason = reason
        if now >= deadline:
            return (
                False,
                f"健康未连续稳定 {wanted:g} 秒：{last_reason or '探测未完成'}",
            )
        sleep(min(1.0, max(0.0, deadline - now)))


def _restart_and_wait(target_sha: str) -> tuple[bool, str]:
    pid = main_pid()
    if pid is None:
        return (
            False,
            "拿不到 systemd 主进程号（/update 需要在 systemctl 管理的服务里运行）",
        )
    try:
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        pass  # 已经退出：systemd 会按 Restart=always 拉起，直接等 marker
    except PermissionError:
        return False, f"无权限向 PID {pid} 发送 SIGTERM"
    if not boot_ready(target_sha, pid):
        return False, f"{int(BOOT_TIMEOUT)} 秒内未等到新进程的 boot marker"
    health_ok, health_reason = _wait_health_stable(target_sha)
    if not health_ok:
        return False, health_reason
    return True, ""


def _backup_runtime_changes(prev: str) -> str:
    """``reset --hard`` 之前，把 RUNTIME_PREFIXES 内的**已跟踪**修改落盘（M5）。

    ``blocking_dirty`` 刻意放过了 ``data/`` 与 ``agentcore/personas/`` 下的已跟踪
    修改（装技能、渲染产物、web 编辑人格是正常现象，不该把更新永久挡住），但
    回滚的 ``reset --hard`` 会把它们一并丢弃——无备份、静默。会丢的是手工改过的
    ``data/skills/*.yaml`` 示例技能、``agentcore/personas/*.md`` 出厂模板这类
    **被跟踪**的文件；未跟踪文件（技能安装产物、渲染图）不受影响，``reset --hard``
    根本不动它们，所以这里只备份 diff 能看见的部分。

    落点 ``data/backups/update-rollback/<时间戳>-<prev12>/``：一份可 ``git apply``
    的 patch + 一份改动文件的原文副本（patch 应用不上时至少能手工拷回）。
    返回备份目录；无改动可备时返回空串。
    """
    # M4（REVIEW-6867995..e079b8d）：diff 输出按 replace 解码——text=True 严格
    # 解码遇到非 UTF-8 的 tracked 运行态文件（内容字节或文件名，quotepath=false
    # 使文件名原样输出）会 UnicodeDecodeError → _run 兜成 127 → 这里静默
    # return，备份既无文件也无痕。patch 里坏字节变 U+FFFD（patch 不再字节
    # 精确），但 files/ 副本始终是字节级 copy2，真身不丢。
    # 线3-L1：diff 基点用 HEAD——裸 `git diff` 只看 worktree-vs-index，
    # staged（git add 过）的运行态改动 reset --hard 会连 index 一起丢且不在
    # 备份内。
    diff = git(
        "-c",
        "core.quotepath=false",
        "diff",
        "HEAD",
        "--binary",
        "--",
        *RUNTIME_PREFIXES,
        decode_errors="replace",
    )
    if diff.returncode != 0 or not diff.stdout.strip():
        # 留痕：diff 这条最需要留痕的路径此前是静默 return（docstring 承诺的
        # 「备份失败只留痕」只覆盖了拷贝阶段的 OSError）
        log(
            f"运行态改动 diff 失败（returncode={diff.returncode}，"
            f"stderr={diff.stderr[:200]}），本次回滚不带备份"
        )
        return ""
    names = [
        p
        for p in git(
            "-c",
            "core.quotepath=false",
            "diff",
            "HEAD",
            "--name-only",
            "--",
            *RUNTIME_PREFIXES,
            decode_errors="replace",
        ).stdout.splitlines()
        if p.strip()
    ]
    dest = (
        ROOT
        / "data"
        / "backups"
        / "update-rollback"
        / f"{time.strftime('%Y%m%d-%H%M%S')}-{prev[:12]}"
    )
    try:
        dest.mkdir(parents=True, exist_ok=True)
        (dest / "files").mkdir(exist_ok=True)
        # 线3-L2：runtime.patch 含人格模板/技能 YAML 全文，显式 0600 落盘
        # （write_text 默认走 umask 落 0644；同目录 update.json/boot.json 均 0600）
        fd = os.open(
            dest / "runtime.patch", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600
        )
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(diff.stdout)
        for name in names:
            src = ROOT / name
            if not src.is_file():
                continue
            target = dest / "files" / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(src, target)
    except OSError as exc:
        # 备份失败不该阻断回滚（回滚是恢复手段），但必须留痕
        log(f"运行态改动备份失败（仍继续回滚）：{exc}")
        return ""
    log(f"运行态改动已备份到 {dest}（{len(names)} 个文件）")
    return str(dest)


def _schema_versions() -> tuple[str, ...] | None:
    """只读查询已应用迁移版本，返回三态。

    ``()`` = 明确未配置数据库（无库可迁移）；``tuple`` = 查询成功；
    ``None`` = 查询失败/无法确认（调用方必须 fail-closed）。不打印 DSN/凭据，
    stdout 只有版本 JSON。用 venv 里的 asyncpg + dotenv，与 bot 的 .env 口径一致。
    """
    py = ROOT / ".venv" / "bin" / "python"
    if not py.is_file():
        return None
    dotenv_path = str(ROOT / ".env")
    code = "\n".join(
        [
            "import asyncio, json, os",
            "from dotenv import load_dotenv",
            f"load_dotenv({dotenv_path!r})",
            "",
            "async def main():",
            "    if not os.environ.get('DATABASE_URL'):",
            "        print('[]')",
            "        return",
            "    import asyncpg",
            "    conn = await asyncpg.connect(os.environ['DATABASE_URL'])",
            "    try:",
            "        rows = await conn.fetch(",
            "            'SELECT version FROM schema_migrations ORDER BY version'",
            "        )",
            "        print(json.dumps([row['version'] for row in rows]))",
            "    finally:",
            "        await conn.close()",
            "",
            "asyncio.run(main())",
        ]
    )
    proc = _run([str(py), "-c", code], timeout=30)
    if proc.returncode != 0:
        return None
    try:
        value = json.loads(proc.stdout.strip())
    except ValueError:
        return None
    return tuple(value) if isinstance(value, list) else None


def _rollback(
    prev: str,
    *,
    schema_before: tuple[str, ...] | None = None,
    verify_schema: bool = False,
) -> tuple[bool, str]:
    """只回滚代码/依赖；数据库迁移前进后禁止假自动回滚（M14）。

    未配置数据库时账本确定为 ``()``，不是查询失败，允许回滚；只有 ``None``
    （查询失败/无法确认）或账本实际变化才拒绝。
    """
    if verify_schema:
        current = _schema_versions()
        if current is None:
            return False, (
                "无法确认数据库迁移状态，拒绝自动回滚代码（旧代码可能无法读取新 schema）。"
                "请人工核对数据库并恢复备份，见 docs/operations.md"
            )
        # 只有“之前和当前都明确未配置数据库”才允许回滚。账本从有值变为
        # ``()``（表丢失/被清空）或提前读取失败（None）都必须 fail-closed。
        no_database = current == () and schema_before == ()
        if not no_database and current != schema_before:
            return False, (
                "数据库迁移账本已变化，拒绝自动回滚代码（旧代码可能 fail-closed）。"
                "请保持当前代码并人工核对数据库/恢复备份，见 docs/operations.md"
            )
    # M5：reset --hard 会连 RUNTIME_PREFIXES 内被放行的已跟踪修改一起丢弃，
    # 先落备份再回滚（见 _backup_runtime_changes）。
    _backup_runtime_changes(prev)
    proc = git("reset", "--hard", prev, timeout=60)
    if proc.returncode != 0:
        return False, f"git reset 失败：{proc.stderr.strip()[-_ROLLBACK_TAIL:]}"
    ok, reason = _sync_and_smoke()
    if not ok:
        return False, f"回滚代码已就位，但重建依赖失败：{reason}"
    ok, reason = _restart_and_wait(prev[:12])
    if not ok:
        return False, f"回滚后仍未能启动：{reason}"
    return True, ""


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="YunBot 生产自更新")
    parser.add_argument(
        "--notify-to", default="", help="结果回执会话：private:<qq> / group:<gid>"
    )
    parser.add_argument(
        "--skip-ci-check",
        action="store_true",
        help="显式跳过目标 SHA 的 GitHub Checks 门禁（默认拒绝无 gh/API 或检查未成功的更新）",
    )
    args = parser.parse_args(argv)

    started = time.time()
    base = {"notify_to": args.notify_to, "started_at": started}

    lock = acquire_lock()
    if lock is None:
        log("已有更新在运行，拒绝")
        # 不要覆盖正在进行的终态：那会让新进程误以为这次更新被拒
        if str(read_state().get("status") or "") not in {"restarting", "rolling_back"}:
            write_state({**base, "status": "refused", "reason": "已有更新在运行"})
        return 3

    ok, reason = preflight()
    if not ok:
        log(f"拒绝更新：{reason}")
        write_state({**base, "status": "refused", "reason": reason})
        return 2

    prev = git("rev-parse", "HEAD").stdout.strip()
    if len(prev) != 40:
        log("拿不到当前提交")
        write_state({**base, "status": "failed", "reason": "拿不到当前提交"})
        return 1

    log(f"fetch {REMOTE}/{BRANCH}")
    proc = git("fetch", "--prune", REMOTE, timeout=180)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip()[-_ROLLBACK_TAIL:]
        write_state({**base, "status": "failed", "reason": f"git fetch 失败：{tail}"})
        return 1

    target = git("rev-parse", f"{REMOTE}/{BRANCH}").stdout.strip()
    if len(target) != 40:
        write_state(
            {**base, "status": "failed", "reason": f"解析 {REMOTE}/{BRANCH} 失败"}
        )
        return 1
    if target == prev:
        log("已是最新")
        write_state(
            {
                **base,
                "status": "up_to_date",
                "from": prev[:12],
                "to": prev[:12],
                "finished_at": time.time(),
            }
        )
        return 0

    if args.skip_ci_check:
        # 门禁被显式跳过必须留痕：否则「更新了没跑过 CI 的提交」在 update.log 里
        # 与正常更新长得一样，事后无从判断这次到底验没验。
        log(
            "已按 --skip-ci-check 跳过 GitHub CI/Checks 门禁：本次更新不校验上游 CI 状态"
        )
    else:
        ci_ok, ci_reason = ci_checks_passed(target)
        if not ci_ok:
            log(f"拒绝更新：{ci_reason}")
            write_state(
                {
                    **base,
                    "status": "refused",
                    "from": prev[:12],
                    "to": target[:12],
                    "reason": ci_reason,
                }
            )
            return 2

    dirty = dirty_paths()
    if dirty:
        incoming = git(
            "-c", "core.quotepath=false", "diff", "--name-only", f"{prev}..{target}"
        ).stdout.splitlines()
        overlap = conflicts_with_incoming(
            dirty, [p.strip() for p in incoming if p.strip()]
        )
        if overlap:
            reason = "本次上游会覆盖运行态文件，先手工处理：" + ", ".join(overlap[:10])
            log(reason)
            write_state(
                {
                    **base,
                    "status": "failed",
                    "from": prev[:12],
                    "to": target[:12],
                    "reason": reason,
                }
            )
            return 1
        log(f"运行态有 {len(dirty)} 处改动，上游未触碰，继续")

    log(f"更新 {prev[:12]} -> {target[:12]}")
    # M14：重启前记录迁移账本。新代码启动可能前进 schema；此时旧代码不能安全
    # 自动回滚。查询失败不阻断更新，但失败后的自动代码回滚也会被禁止。
    schema_before = _schema_versions()
    proc = git("merge", "--ff-only", f"{REMOTE}/{BRANCH}", timeout=120)
    if proc.returncode != 0:
        tail = (proc.stderr or proc.stdout).strip()[-_ROLLBACK_TAIL:]
        write_state(
            {
                **base,
                "status": "failed",
                "from": prev[:12],
                "to": target[:12],
                "reason": f"合并失败（未重启）：{tail}",
            }
        )
        return 1

    ok, reason = _sync_and_smoke()
    if not ok:
        log(f"依赖/冒烟失败，回滚：{reason}")
        write_state(
            {
                **base,
                "status": "rolling_back",
                "from": prev[:12],
                "to": target[:12],
                "reason": reason,
            }
        )
        rb_ok, rb_reason = _rollback(prev)
        write_state(
            {
                **base,
                "status": "rolled_back" if rb_ok else "failed",
                "from": prev[:12],
                "to": target[:12],
                "reason": reason if rb_ok else f"{reason}；回滚失败：{rb_reason}",
                "finished_at": time.time(),
            }
        )
        return 0 if rb_ok else 1

    version = project_version()
    write_state(
        {
            **base,
            "status": "restarting",
            "from": prev[:12],
            "to": target[:12],
            "version": version,
        }
    )
    ok, reason = _restart_and_wait(target[:12])
    if ok:
        log("更新成功")
        write_state(
            {
                **base,
                "status": "ok",
                "from": prev[:12],
                "to": target[:12],
                "version": version,
                "finished_at": time.time(),
            }
        )
        return 0

    log(f"启动校验失败，回滚：{reason}")
    write_state(
        {
            **base,
            "status": "rolling_back",
            "from": prev[:12],
            "to": target[:12],
            "reason": reason,
        }
    )
    rb_ok, rb_reason = _rollback(prev, schema_before=schema_before, verify_schema=True)
    write_state(
        {
            **base,
            "status": "rolled_back" if rb_ok else "unhealthy",
            "from": prev[:12],
            "to": target[:12],
            "reason": reason if rb_ok else f"{reason}；回滚失败：{rb_reason}",
            "finished_at": time.time(),
        }
    )
    return 0 if rb_ok else 1


if __name__ == "__main__":
    sys.exit(main())
