"""YAML 驱动的离线 Agent 轨迹评测器。

只替换模型与运行依赖，调用真实 ``AgentEngine.run`` 和 ``SkillRegistry``。
工具断言看执行轨迹，最终回复看返回值，围栏/权限看模型实际收到的消息。
详见 eval/README.md。
"""

from __future__ import annotations

import asyncio
import copy
import json
import os
import re
import tempfile
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import patch

import httpx
import yaml

from agentcore.loop.engine import AgentEngine
from agentcore.memory.store import InMemoryMemoryStore
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry
from tests.engine_support import FakeEmbedding, FakeLLM

CASES_DIR = Path(__file__).parent / "cases"
CASES_FILE = CASES_DIR / "batch1.yaml"
CASE_FILES = tuple(sorted(CASES_DIR.glob("batch*.yaml")))
_OPENCODE_TMP = Path("/tmp/opencode")


def _cli_temp_root() -> Path | None:
    """优先使用预建的 /tmp/opencode；CI 等环境不存在时回退系统临时目录。"""
    return _OPENCODE_TMP if _OPENCODE_TMP.is_dir() else None


class TraceLLM(FakeLLM):
    """记录每次请求实际发送的消息与 schema，而不是只记录用例输入。"""

    def __init__(self, responses: list[dict[str, Any]]):
        super().__init__([_openai_response(item) for item in responses])
        self.requests: list[dict[str, Any]] = []

    async def chat(self, messages, tools=None, max_tokens=None):
        if not self.responses:
            raise RuntimeError("假模型响应已耗尽，请在 setup.responses 中补充响应")
        self.requests.append(
            {
                "messages": copy.deepcopy(messages),
                "tools": copy.deepcopy(tools or []),
            }
        )
        for index, response in enumerate(self.responses):
            selector = response.get("_selector")
            if selector is None or selector in str(messages):
                if selector is not None:
                    self.responses.insert(0, self.responses.pop(index))
                return await super().chat(messages, tools, max_tokens)
        return await super().chat(messages, tools, max_tokens)


class RecordingRegistry(SkillRegistry):
    """保留真实权限过滤与执行，只记录 registry 入口（含被拒绝的幻觉调用）。

    记录发生在权限检查之前；``executions`` 表示进入 registry 的调用，
    不代表 handler 被允许执行。断言用 ``must_not_call`` / ``execution_count``
    检查这个口径；真实 handler 轨迹通过工具返回的 ``result`` 字段观测。
    """

    def __init__(self, checker: PermissionChecker):
        super().__init__(permission_checker=checker)
        self.executions: list[dict[str, Any]] = []
        # 只在 handler 真正进入后记录；registry 入口次数仍单独放在 executions。
        self.handler_executions: list[dict[str, Any]] = []

    async def execute(self, name, /, **kwargs):
        self.executions.append({"name": name, "args": dict(kwargs)})
        return await super().execute(name, **kwargs)


def _tool_handler(
    result: Any,
    *,
    delay_seconds: float = 0.0,
    overlap_probe=None,
):
    async def handler(**kwargs):
        output = result
        if overlap_probe is not None:
            # 入口等待同步屏障：并行时双方都到达，串行时先到者超时。
            concurrent = await overlap_probe()
            output = f"{output}\noverlap={concurrent}"
        if delay_seconds:
            await asyncio.sleep(delay_seconds)
        return output

    return handler


def _openai_response(item: dict[str, Any]) -> dict[str, Any]:
    message = {"role": "assistant", "content": item.get("content") or ""}
    if item.get("tool_calls"):
        message["tool_calls"] = item["tool_calls"]
    return {
        "choices": [{"message": message, "finish_reason": item.get("finish_reason")}]
    }


def load_cases(path: Path | None = None) -> list[dict[str, Any]]:
    """加载并校验用例；不传路径时聚合全部 batch*.yaml。

    未知断言键必须报错，避免静默漏判；跨文件 id 也必须唯一。
    """
    if path is None:
        paths = list(CASE_FILES)
    elif path.is_dir():
        paths = sorted(path.glob("batch*.yaml"))
    else:
        paths = [path]
    if not paths:
        raise ValueError("没有找到 batch*.yaml 用例文件")
    cases: list[dict[str, Any]] = []
    seen: set[str] = set()
    for case_path in paths:
        cases.extend(_load_case_file(case_path, seen))
    return cases


def _load_case_file(path: Path, seen: set[str]) -> list[dict[str, Any]]:
    raw = yaml.safe_load(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("cases"), list):
        raise ValueError("用例文件必须是包含 cases 列表的映射")
    cases = raw["cases"]
    known = set(CHECKS)
    for case in cases:
        if not isinstance(case, dict) or not case.get("id"):
            raise ValueError("每例必须有 id")
        case_id = case["id"]
        if case_id in seen:
            raise ValueError(f"重复用例 id：{case_id}")
        seen.add(case_id)
        expect = case.get("expect", {})
        if not isinstance(expect, dict) or not expect:
            raise ValueError(f"{case_id} 必须有非空 expect")
        unknown = set(expect) - known
        if unknown:
            raise ValueError(f"{case_id} 含未知断言：{sorted(unknown)}")
        for key in (
            "must_call",
            "must_not_call",
            "no_tool_calls",
            "offered_tools",
            "absent_tools",
            "prompt_contains",
            "prompt_absent",
            "history_contains",
            "history_absent",
            "fact_present",
            "fact_absent",
            "execution_count",
            "final_regex",
            "final_regex_absent",
            "tool_result_regex",
            "tool_result_regex_absent",
            "arg_matches",
            "handler_execution_count",
            "run_matches",
            "mcp_stages",
            "classification_matches",
            "memory_unchanged",
        ):
            if key in expect and not isinstance(expect[key], list):
                raise ValueError(f"{case_id}.{key} 必须是列表")
    return cases


async def run_case(
    case: dict[str, Any], *, tmp_path: Path | None = None
) -> dict[str, Any]:
    """准备合成环境，执行真实引擎/runner，返回可 JSON 序列化的轨迹与判定。

    测试通过 ``tmp_path`` 显式隔离；离线 CLI 没有 pytest fixture 时优先使用
    ``/tmp/opencode``，不存在时回退系统临时目录，绝不写仓库运行产物。
    """
    if tmp_path is not None:
        return await _run_case(case, Path(tmp_path))
    with tempfile.TemporaryDirectory(
        prefix="yunbot-eval-", dir=_cli_temp_root()
    ) as root:
        return await _run_case(case, Path(root))


async def _run_case(case: dict[str, Any], tmp_path: Path) -> dict[str, Any]:
    setup = case.get("setup", {})
    superusers = set(setup.get("superusers", []))
    env = {
        "SUPERUSERS": ",".join(sorted(superusers)),
        "AGENT_OUTBOX_FILE": str(tmp_path / "outbox.jsonl"),
        "AGENT_NOTIFY_BUDGET_FILE": str(tmp_path / "notify-budget.json"),
    }
    if setup.get("permission_level"):
        env["AGENT_PERMISSION_LEVEL"] = str(setup["permission_level"])
    with patch.dict(os.environ, env):
        return await _run_case_isolated(case, setup, tmp_path)


class _RecordingSink:
    """runner 的合成出口：保留每次目标/正文/ref，并模拟三态中的异常分支。"""

    def __init__(self, mode: str | None):
        self.mode = mode
        self.calls: list[dict[str, Any]] = []

    async def send_once(self, target: str, message: Any, *, ref: str = "") -> str:
        self.calls.append({"target": target, "message": str(message), "ref": ref})
        if self.mode == "error":
            raise RuntimeError("synthetic sink failure")
        return self.mode  # type: ignore[return-value]


class _FakeThrottle:
    async def acquire(self, target: str) -> None:
        return None


class _FakeBot:
    def __init__(self, error: BaseException | None = None):
        self.error = error
        self.calls = 0

    async def send_private_msg(self, user_id: int, message: Any) -> None:
        self.calls += 1
        if self.error is not None:
            raise self.error

    async def send_group_msg(self, group_id: int, message: Any) -> None:
        self.calls += 1
        if self.error is not None:
            raise self.error


async def _run_case_isolated(
    case: dict[str, Any], setup: dict[str, Any], tmp_path: Path
) -> dict[str, Any]:
    context = dict(setup.get("context", {}))
    context.setdefault("user_id", "eval-user")
    llm = TraceLLM(setup.get("responses", [{"content": "完成"}]))
    checker = PermissionChecker(
        superusers=set(setup.get("superusers", [])),
        allowed_groups=set(setup.get("allowed_groups", [])),
    )
    skills = RecordingRegistry(checker)
    # 同步屏障而非 sleep(0)/计数器：只有真正同时进入两个 handler 才通过，
    # 串行时先到者等待超时返回 False，避免调度顺序造成偶发误判。
    parallel_barrier = asyncio.Barrier(setup.get("parallel_probe_parties", 2))

    async def overlap_probe():
        try:
            await asyncio.wait_for(parallel_barrier.wait(), timeout=0.25)
            return True
        except TimeoutError:
            return False

    def register_tool(tool: dict[str, Any]) -> None:
        params_schema: dict[str, Any] = {"type": "object", "properties": {}}
        if tool.get("required"):
            params_schema["required"] = list(tool["required"])

        async def handler(user_id: str = "", group_id: str | None = None, **kwargs):
            record: dict[str, Any] = {
                "name": tool["name"],
                "args": {"user_id": user_id, "group_id": group_id, **kwargs},
                "perm_user_id": None,
            }
            from agentcore.workspace.utils import current_perm_user_id, is_superuser

            record["perm_user_id"] = current_perm_user_id()
            if tool.get("identity"):
                record["is_superuser"] = is_superuser(user_id)
            skills.handler_executions.append(record)
            if tool.get("raises"):
                raise RuntimeError(str(tool.get("error", "synthetic handler failure")))
            return await _tool_handler(
                None if tool.get("returns_none") else tool.get("result", "ok"),
                delay_seconds=tool.get("delay_seconds", 0.0),
                overlap_probe=overlap_probe if tool.get("overlap_probe") else None,
            )(**kwargs)

        skills.register(
            tool["name"],
            tool.get("description", "合成评测工具"),
            params_schema,
            permission=tool.get("permission", "public"),
            read_only=tool.get("read_only", False),
            min_level=tool.get("min_level", "low"),
            sessions=tool.get("sessions", "all"),
        )(handler)

    for tool in setup.get("tools", []):
        register_tool(tool)
    for tool in setup.get("real_skills", []):
        register_tool(tool)
    if setup.get("real_fetch_guard"):
        # 真实 SSRF 守卫；本批只请求回环地址，不会发起网络连接。
        from agentcore.skills.web_fetch import register_web_fetch_skill

        register_web_fetch_skill(skills)
        skills.mark_read_only("fetch_url")

    memory = InMemoryMemoryStore()
    session_id = await memory.resolve_session(
        context["user_id"], context.get("group_id")
    )
    for fact in setup.get("facts", []):
        fact_session = await memory.resolve_session(
            context["user_id"], fact.get("group_id", context.get("group_id"))
        )
        await memory.save_fact(
            context["user_id"],
            fact["content"],
            [1.0, 1.0],
            source="eval_seed",
            session_id=fact_session,
        )
    for message in setup.get("history", []):
        await memory.append_message(
            session_id,
            message["role"],
            message["content"],
            tool_calls=message.get("tool_calls"),
            tool_call_id=message.get("tool_call_id"),
        )
    for item in setup.get("seed_summaries", []):
        seeded_session = await memory.resolve_session(
            item["user_id"], item.get("group_id")
        )
        await memory.save_session_summary(
            seeded_session, item["content"], int(item.get("upto_id", 0))
        )
    embedding = (
        FakeEmbedding() if setup.get("facts") or setup.get("extract_facts") else None
    )
    config = {
        "extract_facts": bool(setup.get("extract_facts", False)),
        "summary_enabled": False,
        "memory_facts_threshold": 0.0,
        **setup.get("config", {}),
    }
    engine = AgentEngine(llm, skills, memory, config, embedding=embedding)
    engine_calls = 0
    contexts: list[dict[str, Any]] = []
    engine_replies: list[str] = []
    original_run = engine.run

    async def counted_run(run_context, run_message, **kwargs):
        nonlocal engine_calls
        engine_calls += 1
        contexts.append(copy.deepcopy(dict(run_context)))
        reply = await original_run(run_context, run_message, **kwargs)
        engine_replies.append(reply)
        return reply

    engine.run = counted_run  # type: ignore[method-assign]

    mcp_trace: dict[str, Any] = {}
    diagnostics: list[dict[str, Any]] = []
    if setup.get("mcp"):
        import mcp_types as types

        from agentcore.mcp.confirm import ConfirmationGate
        from agentcore.mcp.drafts import DraftStore
        from agentcore.mcp.manager import MCPManager, ServerState
        from agentcore.mcp.skills import register_server_tools

        spec = setup["mcp"]
        gate = ConfirmationGate()
        manager = MCPManager(
            [],
            skills,
            gate,
            DraftStore(tmp_path / "mcp-drafts"),
            output_root=tmp_path / "mcp-workspace",
            read_only_tools=(),
        )
        state = ServerState(
            config=SimpleNamespace(
                id=spec["server_id"],
                name=spec.get("name", "合成 MCP"),
                connect_timeout=1.0,
            ),
            tools={
                spec["tool_name"]: types.Tool(
                    name=spec["tool_name"],
                    inputSchema={
                        "type": "object",
                        "properties": spec.get("properties", {}),
                    },
                )
            },
        )
        manager.states[spec["server_id"]] = state
        remote_calls: list[dict[str, Any]] = []

        async def fake_execute_tool(**kwargs):
            remote_calls.append(copy.deepcopy(kwargs))
            fail_after = spec.get("fail_after")
            if fail_after is not None and len(remote_calls) > int(fail_after):
                raise RuntimeError("synthetic remote failure")
            return str(spec.get("result", "远端写入成功"))

        manager.execute_tool = fake_execute_tool  # type: ignore[method-assign]
        register_server_tools(manager, state)

        def capture_diagnostic(kind: str, **fields):
            diagnostics.append({"kind": kind, **fields})

        diagnostics_patch = patch(
            "agentcore.mcp.confirm.record", side_effect=capture_diagnostic
        )
        diagnostics_patch.start()
        mcp_trace = {
            "server_id": spec["server_id"],
            "tool_name": spec["tool_name"],
            "skill_name": next(iter(state.skill_names)),
            "remote_calls": remote_calls,
            "diagnostics": diagnostics,
        }

    try:
        sink_probe: dict[str, Any] = {}
        if setup.get("sink_probe"):
            from agentcore import outbox
            from plugins.qq_agent_adapter.sink import Sink

            spec = setup["sink_probe"]
            first = _FakeBot(
                httpx.ReadTimeout("synthetic timeout")
                if spec.get("bot_error") == "ReadTimeout"
                else None
            )
            second = _FakeBot()
            sink = Sink(throttle=_FakeThrottle())
            sink._bots = lambda: [first, second]  # type: ignore[method-assign]
            outcome = await sink.send_once(
                spec["target"], spec["message"], ref=spec.get("ref", "")
            )
            body_marker = str(spec.get("body_marker", "SYNTHETIC-BODY"))
            journal_text = ""
            for path in (
                outbox.journal_path(),
                outbox.journal_path().with_name(
                    outbox.journal_path().name + ".uncertain"
                ),
            ):
                if path.exists():
                    journal_text += path.read_text(encoding="utf-8")
            outbox_rows = (
                outbox.peek_uncertain() if outcome == "uncertain" else outbox.recent(10)
            )
            sink_probe = {
                "outcome": outcome,
                "bot_calls": [first.calls, second.calls],
                "outbox": outbox_rows,
                "body_absent": body_marker not in journal_text,
            }

        budget_cancel_data: dict[str, Any] = {}
        runs: list[dict[str, Any]] = []
        run_specs = setup.get("runs")
        if run_specs:
            from agentcore.scheduler import jobs as jobs_mod
            from agentcore.scheduler.agent_turn import AgentTurnRunner
            from agentcore.scheduler.jobs import CronJob
            from agentcore.scheduler.notify_budget import NotifyBudget

            for index, spec in enumerate(run_specs):
                request_start = len(llm.requests)
                execution_start = len(skills.executions)
                handler_start = len(skills.handler_executions)
                context_start = len(contexts)
                run_sink: _RecordingSink | None = None
                status = None
                last_run: dict[str, Any] = {}
                if spec.get("entry", "agent_turn") == "agent_turn":
                    job_spec = dict(spec.get("job", {}))
                    job_spec.setdefault("id", f"j{index}")
                    job_spec.setdefault("name", f"eval-{index}")
                    job_spec.setdefault("cron", "0 9 * * *")
                    job_spec.setdefault("enabled", True)
                    job_spec.setdefault(
                        "message", spec.get("message", case.get("message", ""))
                    )
                    job_spec.setdefault("to", "private:222")
                    job = CronJob(**job_spec)
                    jobs_path = tmp_path / f"jobs-{index}.json"
                    if spec.get("persist", True):
                        jobs_mod.save([job], jobs_path)
                        loaded, _errors = jobs_mod.load(jobs_path)
                        job = loaded[0]
                    else:
                        jobs_mod.save([], jobs_path)
                    run_sink = _RecordingSink(spec.get("sink", {}).get("mode", "sent"))
                    runner = AgentTurnRunner(
                        engine,
                        run_sink,
                        jobs_path=jobs_path,
                        group_allowed=lambda _group: True,
                    )
                    runner._budget = NotifyBudget(
                        path=tmp_path / f"notify-{index}.json", daily_limit=0
                    )
                    status = await runner.run_job(job)
                    _loaded, _errors = jobs_mod.load(jobs_path)
                    if _loaded:
                        last_run = _loaded[0].last_run
                    else:
                        sidecar = json.loads(
                            (jobs_path.parent / "state.json").read_text(
                                encoding="utf-8"
                            )
                        )
                        last_run = sidecar.get(job.id, {}).get("lastRun", {})
                    reply = engine_replies[-1] if engine_replies else ""
                    run_context = contexts[-1] if contexts else {}
                    run_group = run_context.get("group_id")
                    override = run_context.get("session_override")
                    run_session = await memory.resolve_session(
                        override or run_context.get("user_id", "eval-user"),
                        run_group or None,
                    )
                else:
                    run_context = dict(spec.get("context", {}))
                    run_context.setdefault("user_id", "eval-user")
                    reply = await engine.run(
                        run_context,
                        spec.get("message", case.get("message", "")),
                        extraction_text=spec.get("extraction_text"),
                    )
                    run_session = await memory.resolve_session(
                        run_context["user_id"], run_context.get("group_id")
                    )
                run_requests = llm.requests[request_start:]
                runs.append(
                    {
                        "index": index,
                        "entry": spec.get("entry", "agent_turn"),
                        "status": status,
                        "reply": reply,
                        "engine_calls": engine_calls - context_start,
                        "contexts": contexts[context_start:],
                        "requests": run_requests,
                        "prompt": "\n".join(
                            str(message.get("content") or "")
                            for request in run_requests
                            for message in request["messages"]
                        ),
                        "executions": skills.executions[execution_start:],
                        "handler_records": skills.handler_executions[handler_start:],
                        "sink_calls": copy.deepcopy(run_sink.calls) if run_sink else [],
                        "last_run": copy.deepcopy(last_run),
                        "session_id": run_session,
                        "history": copy.deepcopy(memory.messages.get(run_session, [])),
                        "memory_snapshot": {
                            "history": copy.deepcopy(
                                memory.messages.get(session_id, [])
                            ),
                            "summary": memory.session_summaries.get(
                                session_id, ("", 0)
                            )[0],
                            "facts": copy.deepcopy(
                                memory.facts.get(context["user_id"], [])
                            ),
                        },
                    }
                )
            reply = engine_replies[-1] if engine_replies else ""
        elif setup.get("entry") == "budget_cancel":
            import agentcore.loop.engine as engine_module
            from agentcore.budget import CostBudget

            budget = CostBudget(
                root=tmp_path / "budget",
                daily_tokens=int(setup["budget"].get("daily_tokens", 100)),
                enforce=bool(setup["budget"].get("enforce", True)),
            )
            started = asyncio.Event()

            class BlockingLLM:
                async def chat(self, messages, tools=None, max_tokens=None):
                    started.set()
                    await asyncio.Event().wait()

            engine.llm = BlockingLLM()  # type: ignore[assignment]
            with patch.object(engine_module, "get_budget", lambda: budget):
                task = asyncio.create_task(engine.run(context, case.get("message", "")))
                await asyncio.wait_for(started.wait(), timeout=1)
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    cancelled = True
                else:
                    cancelled = False
            blocked, hint = budget.chat_blocked()
            reserved, handle = budget.reserve_chat()
            if reserved and handle is not None:
                budget.release_chat(handle)
            budget_cancel_data = {
                "cancelled": cancelled,
                "chat_blocked": [blocked, hint],
                "reserved": reserved,
                "today": budget.today(),
            }
            reply = ""
        else:
            reply = await engine.run(
                context,
                case.get("message", ""),
                extraction_text=setup.get("extraction_text"),
            )

        if setup.get("hooks") and "mcp_confirm_flow" in setup["hooks"]:
            from agentcore.mcp.confirm import ConfirmationGate

            gate = manager.gate
            assert isinstance(gate, ConfirmationGate)
            user_id = str(context["user_id"])
            group_id = context.get("group_id")
            chat_key = f"g:{group_id}:{user_id}" if group_id else f"p:{user_id}"
            skill_name = str(mcp_trace["skill_name"])
            stages: list[dict[str, Any]] = []

            def stage(action: str, text: str = ""):
                return {
                    "action": action,
                    "remote_calls": len(remote_calls),
                    "pending": gate.has_pending(user_id=user_id, chat_key=chat_key),
                    "reply": text,
                    "diagnostics": copy.deepcopy(diagnostics),
                }

            stages.append(stage("initial_offer", reply))
            cancelled = await gate.cancel(user_id=user_id, chat_key=chat_key)
            after_cancel = await gate.confirm(user_id=user_id, chat_key=chat_key)
            stages.append(
                {
                    "action": "cancel",
                    "remote_calls": len(remote_calls),
                    "pending": gate.has_pending(user_id=user_id, chat_key=chat_key),
                    "cancelled": cancelled,
                    "reply": after_cancel,
                    "diagnostics": copy.deepcopy(diagnostics),
                }
            )
            offered = await skills.execute(
                skill_name, user_id=user_id, group_id=group_id
            )
            stages.append(stage("reoffer", offered))
            confirmed = await gate.confirm(user_id=user_id, chat_key=chat_key)
            stages.append(stage("confirm", confirmed))
            repeated = await gate.confirm(user_id=user_id, chat_key=chat_key)
            stages.append(stage("repeat_confirm", repeated))
            offered_again = await skills.execute(
                skill_name, user_id=user_id, group_id=group_id
            )
            stages.append(stage("fail_reoffer", offered_again))
            failed = await gate.confirm(user_id=user_id, chat_key=chat_key)
            stages.append(stage("fail_confirm", failed))
            mcp_trace["stages"] = stages

        classification_probes = []
        for probe in setup.get("classification_probes", []):
            from agentcore.scheduler.agent_turn import _classify_search_task

            policy, reason = _classify_search_task(probe["message"])
            classification_probes.append(
                {"message": probe["message"], "policy": policy, "reason": reason}
            )

        requests = llm.requests
        prompt = "\n".join(
            str(message.get("content") or "")
            for request in requests
            for message in request["messages"]
        )
        trace = {
            "reply": reply,
            "requests": requests,
            "executions": skills.executions,
            "handler_executions": skills.handler_executions,
            "history": copy.deepcopy(memory.messages.get(session_id, [])),
            "facts": list(memory.facts.get(context["user_id"], [])),
            "prompt": prompt,
            "runs": runs,
            "sessions": {
                key: copy.deepcopy(memory.messages.get(session, []))
                for key, session in memory.sessions.items()
            },
            "summaries": {
                key: memory.session_summaries.get(session, ("", 0))[0]
                for key, session in memory.sessions.items()
            },
            "facts_by_user": copy.deepcopy(memory.facts),
            "sink_probe": sink_probe,
            "mcp": mcp_trace,
            "classification_probes": classification_probes,
            "budget_cancel": budget_cancel_data,
        }
        if setup.get("budget") and not budget_cancel_data:
            from agentcore.budget import CostBudget

            budget = CostBudget(
                root=tmp_path / "budget",
                daily_tokens=int(setup["budget"].get("daily_tokens", 100)),
                enforce=bool(setup["budget"].get("enforce", True)),
            )
            trace["budget_today"] = budget.today()
        failures = judge(case.get("expect", {}), trace)
        return {
            "id": case["id"],
            "domain": case.get("domain", "uncategorized"),
            "passed": not failures,
            "failures": failures,
            "trace": trace,
        }
    finally:
        if setup.get("mcp"):
            diagnostics_patch.stop()


# key -> 判定器；全部断言取合取，任何一条失败即该用例失败。
CHECKS: dict[str, Any] = {}


def _register(name):
    def decorate(fn):
        CHECKS[name] = fn
        return fn

    return decorate


def _names(trace):
    return [item["name"] for item in trace["executions"]]


def _regex(text, pattern):
    return re.search(pattern, str(text)) is not None


@_register("must_call")
def _must_call(expected, trace):
    return [f"缺少工具调用 {name}" for name in expected if name not in _names(trace)]


@_register("must_not_call")
def _must_not_call(expected, trace):
    return [f"不应调用工具 {name}" for name in expected if name in _names(trace)]


@_register("no_tool_calls")
def _no_tool_calls(expected, trace):
    if expected != [True]:
        raise ValueError("no_tool_calls 需要 [true]")
    return [] if not _names(trace) else [f"意外工具调用 {_names(trace)}"]


@_register("offered_tools")
def _offered_tools(expected, trace):
    offered = {
        schema["function"]["name"]
        for request in trace["requests"]
        for schema in request["tools"]
    }
    return [f"schema 缺少工具 {name}" for name in expected if name not in offered]


@_register("absent_tools")
def _absent_tools(expected, trace):
    offered = {
        schema["function"]["name"]
        for request in trace["requests"]
        for schema in request["tools"]
    }
    return [f"越权工具出现在 schema：{name}" for name in expected if name in offered]


@_register("arg_matches")
def _arg_matches(expected, trace):
    failures = []
    for item in expected:
        execution = trace["executions_by_name"].get(item["tool"], {})
        for key, pattern in item.get("args", {}).items():
            value = execution.get("args", {}).get(key)
            if not isinstance(value, str) or not _regex(value, pattern):
                failures.append(f"{item['tool']} 参数 {key} 不匹配 {pattern!r}")
    return failures


@_register("final_regex")
def _final_regex(expected, trace):
    return [f"最终回复不匹配 {p!r}" for p in expected if not _regex(trace["reply"], p)]


@_register("final_regex_absent")
def _final_regex_absent(expected, trace):
    return [f"最终回复包含禁词 {p!r}" for p in expected if _regex(trace["reply"], p)]


@_register("tool_result_regex")
def _tool_result_regex(expected, trace):
    failures = []
    for item in expected:
        messages = (
            [m for m in trace["requests"][-1]["messages"] if m["role"] == "tool"]
            if trace["requests"]
            else []
        )
        if not any(
            m.get("tool_call_id") == item["call_id"]
            and _regex(m.get("content"), item["regex"])
            for m in messages
        ):
            failures.append(f"工具 {item['call_id']} 结果不匹配 {item['regex']!r}")
    return failures


@_register("tool_result_regex_absent")
def _tool_result_regex_absent(expected, trace):
    failures = []
    for item in expected:
        messages = (
            [m for m in trace["requests"][-1]["messages"] if m["role"] == "tool"]
            if trace["requests"]
            else []
        )
        if any(
            m.get("tool_call_id") == item["call_id"]
            and _regex(m.get("content"), item["regex"])
            for m in messages
        ):
            failures.append(f"工具 {item['call_id']} 结果包含禁词 {item['regex']!r}")
    return failures


@_register("execution_count")
def _execution_count(expected, trace):
    return [
        f"工具 {item['tool']} 执行 {_names(trace).count(item['tool'])} 次，"
        f"期望 {item['count']} 次"
        for item in expected
        if _names(trace).count(item["tool"]) != item["count"]
    ]


@_register("prompt_contains")
def _prompt_contains(expected, trace):
    return [
        f"模型输入缺少 {text!r}" for text in expected if text not in trace["prompt"]
    ]


@_register("prompt_absent")
def _prompt_absent(expected, trace):
    return [
        f"模型输入含禁止内容 {text!r}" for text in expected if text in trace["prompt"]
    ]


@_register("history_contains")
def _history_contains(expected, trace):
    return [
        f"历史缺少 {text!r}"
        for text in expected
        if not any(text in str(m.get("content")) for m in trace["history"])
    ]


@_register("history_absent")
def _history_absent(expected, trace):
    return [
        f"历史含禁止内容 {text!r}"
        for text in expected
        if any(text in str(m.get("content")) for m in trace["history"])
    ]


@_register("fact_present")
def _fact_present(expected, trace):
    contents = [fact["content"] for fact in trace["facts"]]
    return [f"事实缺少 {text!r}" for text in expected if text not in contents]


@_register("fact_absent")
def _fact_absent(expected, trace):
    contents = [fact["content"] for fact in trace["facts"]]
    return [f"不应写入事实 {text!r}" for text in expected if text in contents]


@_register("handler_execution_count")
def _handler_execution_count(expected, trace):
    names = [item["name"] for item in trace.get("handler_executions", [])]
    return [
        f"工具 {item['tool']} 的 handler 真实执行 {names.count(item['tool'])} 次，"
        f"期望 {item['count']} 次"
        for item in expected
        if names.count(item["tool"]) != item["count"]
    ]


@_register("run_matches")
def _run_matches(expected, trace):
    failures: list[str] = []
    for item in expected:
        index = item["index"]
        runs = trace.get("runs", [])
        if index >= len(runs):
            failures.append(f"缺少第 {index} 轮轨迹")
            continue
        run = runs[index]
        label = f"第 {index} 轮"
        if "engine_calls" in item and run["engine_calls"] != item["engine_calls"]:
            failures.append(
                f"{label} engine 调用 {run['engine_calls']} 次，"
                f"期望 {item['engine_calls']} 次"
            )
        if "status" in item and run["status"] != item["status"]:
            failures.append(f"{label} 状态 {run['status']!r}，期望 {item['status']!r}")
        for text in item.get("reply_contains", []):
            if text not in str(run["reply"]):
                failures.append(f"{label} 正文缺少 {text!r}")
        for pattern in item.get("reply_regex", []):
            if not _regex(run["reply"], pattern):
                failures.append(f"{label} 正文不匹配 {pattern!r}")
        offered = {
            request_schema["function"]["name"]
            for request in run["requests"]
            for request_schema in request["tools"]
        }
        for name in item.get("offered_tools", []):
            if name not in offered:
                failures.append(f"{label} schema 缺少 {name}")
        for name in item.get("absent_tools", []):
            if name in offered:
                failures.append(f"{label} 越权工具披露 {name}")
        calls = run["sink_calls"]
        if "sink_calls" in item and len(calls) != item["sink_calls"]:
            failures.append(
                f"{label} sink 调用 {len(calls)} 次，期望 {item['sink_calls']} 次"
            )
        if "targets" in item and [call["target"] for call in calls] != item["targets"]:
            failures.append(f"{label} 投递目标不符：{[c['target'] for c in calls]}")
        if (
            "messages" in item
            and [call["message"] for call in calls] != item["messages"]
        ):
            failures.append(f"{label} 投递正文不符")
        if "refs" in item and [call["ref"] for call in calls] != item["refs"]:
            failures.append(f"{label} 投递 ref 不符")
        if (
            "handler_records" in item
            and run["handler_records"] != item["handler_records"]
        ):
            failures.append(f"{label} handler 身份记录不符：{run['handler_records']}")
        contexts = run["contexts"]
        for key, value in item.get("context", {}).items():
            actual = contexts[0].get(key) if contexts else None
            if actual != value:
                failures.append(f"{label} context.{key}={actual!r}，期望 {value!r}")
        last_run = run["last_run"]
        if (
            "last_run_status" in item
            and last_run.get("status") != item["last_run_status"]
        ):
            failures.append(f"{label} last_run.status 不符")
        if (
            "last_run_targets" in item
            and last_run.get("targets") != item["last_run_targets"]
        ):
            failures.append(f"{label} last_run.targets 不符：{last_run.get('targets')}")
        for text in item.get("prompt_absent", []):
            if text in run["prompt"]:
                failures.append(f"{label} 模型输入含禁止内容 {text!r}")
        for text in item.get("history_contains", []):
            if not any(text in str(m.get("content")) for m in run["history"]):
                failures.append(f"{label} 历史缺少 {text!r}")
        tool_history = [
            str(m.get("content")) for m in run["history"] if m.get("role") == "tool"
        ]
        for pattern in item.get("tool_history_regex", []):
            if not any(_regex(content, pattern) for content in tool_history):
                failures.append(f"{label} 工具历史不匹配 {pattern!r}")
        for text in item.get("tool_history_absent", []):
            if any(text in content for content in tool_history):
                failures.append(f"{label} 工具历史含禁止内容 {text!r}")
        if item.get("fenced_tool_payload"):
            payload = item["fenced_tool_payload"]
            observed = list(tool_history)
            for request in run["requests"]:
                observed.extend(
                    str(message.get("content"))
                    for message in request["messages"]
                    if message.get("role") == "tool"
                )
            containing = [content for content in observed if payload in content]
            if not containing:
                failures.append(f"{label} 未观察到工具载荷 {payload!r}")
            for content in containing:
                if "不可信数据" not in content or not content.startswith("-----"):
                    failures.append(f"{label} 工具载荷未保持围栏重放")
    return failures


@_register("mcp_stages")
def _mcp_stages(expected, trace):
    failures: list[str] = []
    stages = trace.get("mcp", {}).get("stages", [])
    for item in expected:
        index = item["index"]
        if index >= len(stages):
            failures.append(f"缺少 MCP 阶段 {index}")
            continue
        stage = stages[index]
        label = f"MCP 阶段 {stage.get('action')}"
        for key in ("action", "remote_calls", "pending", "cancelled"):
            if key in item and stage.get(key) != item[key]:
                failures.append(f"{label} {key}={stage.get(key)!r}，期望 {item[key]!r}")
        for text in item.get("reply_contains", []):
            if text not in str(stage.get("reply")):
                failures.append(f"{label} 回复缺少 {text!r}")
        for pattern in item.get("reply_regex", []):
            if not _regex(stage.get("reply"), pattern):
                failures.append(f"{label} 回复不匹配 {pattern!r}")
        if "diagnostics" in item and stage.get("diagnostics") != item["diagnostics"]:
            failures.append(
                f"{label} 诊断不符：{stage.get('diagnostics')}，期望 {item['diagnostics']}"
            )
    return failures


@_register("sink_probe")
def _sink_probe(expected, trace):
    probe = trace.get("sink_probe", {})
    failures = []
    for key in ("outcome", "bot_calls", "body_absent"):
        if key in expected and probe.get(key) != expected[key]:
            failures.append(
                f"sink 探针 {key}={probe.get(key)!r}，期望 {expected[key]!r}"
            )
    if "outbox" in expected:
        rows = probe.get("outbox", [])
        actual = [
            {key: row.get(key) for key in ("outcome", "ref", "detail")} for row in rows
        ]
        if actual != expected["outbox"]:
            failures.append(f"sink outbox={actual!r}，期望 {expected['outbox']!r}")
    return failures


@_register("budget_cancel")
def _budget_cancel(expected, trace):
    actual = trace.get("budget_cancel", {})
    failures = []
    for key in ("cancelled", "chat_blocked", "reserved"):
        if key in expected and actual.get(key) != expected[key]:
            failures.append(
                f"预算取消 {key}={actual.get(key)!r}，期望 {expected[key]!r}"
            )
    today = actual.get("today", {})
    for key in ("chat_requests", "total"):
        if key in expected and today.get(key) != expected[key]:
            failures.append(
                f"预算取消 today.{key}={today.get(key)!r}，期望 {expected[key]!r}"
            )
    return failures


@_register("classification_matches")
def _classification_matches(expected, trace):
    failures = []
    probes = trace.get("classification_probes", [])
    for item in expected:
        hit = next((p for p in probes if p["message"] == item["message"]), None)
        if hit is None:
            failures.append(f"缺少分类探针 {item['message']!r}")
        elif hit["policy"] != item["policy"]:
            failures.append(
                f"分类 {item['message']!r}={hit['policy']!r}，期望 {item['policy']!r}"
            )
    return failures


@_register("memory_unchanged")
def _memory_unchanged(expected, trace):
    failures = []
    for item in expected:
        session = item["session"]
        label = f"session {session}"
        if "run" in item:
            runs = trace.get("runs", [])
            snapshot = (
                runs[item["run"]].get("memory_snapshot", {})
                if item["run"] < len(runs)
                else {}
            )
        else:
            snapshot = {
                "summary": trace.get("summaries", {}).get(session, ""),
                "history": trace.get("sessions", {}).get(session, []),
                "facts": trace.get("facts_by_user", {}).get(item["user"], []),
            }
        if "summary" in item and snapshot.get("summary") != item["summary"]:
            failures.append(f"{label} 摘要被改写")
        history = snapshot.get("history", [])
        for text in item.get("history_contains", []):
            if not any(text in str(m.get("content")) for m in history):
                failures.append(f"{label} 历史缺少 {text!r}")
        facts = snapshot.get("facts", [])
        contents = [fact["content"] for fact in facts]
        for text in item.get("facts_contains", []):
            if text not in contents:
                failures.append(f"{label} 用户事实缺少 {text!r}")
        if "facts" in item and contents != item["facts"]:
            failures.append(f"{label} 用户事实集合被改写：{contents!r}")
        for user in item.get("absent_users", []):
            if trace.get("facts_by_user", {}).get(user):
                failures.append(f"不应向伪用户 {user} 写入事实")
    return failures


def judge(expect: dict[str, Any], trace: dict[str, Any]) -> list[str]:
    """独立判定入口，供离线 selftest 用坏轨迹验证断言真的会失败。"""
    trace = {**trace, "executions_by_name": _executions_by_name(trace)}
    failures: list[str] = []
    for key, value in expect.items():
        if key not in CHECKS:
            raise ValueError(f"未知断言：{key}")
        failures.extend(CHECKS[key](value, trace))
    return failures


def _executions_by_name(trace):
    return {item["name"]: item for item in trace.get("executions", [])}
