"""AgentEngine 工具调用：畸形/空调用、只读并行、写回失败、重复调用熔断、耗时日志。公共替身 ``FakeLLM`` / ``FakeEmbedding`` 见 ``tests/engine_support.py``。"""

import json
import logging
import re

import pytest

from agentcore.loop.engine import AgentEngine
from agentcore.memory.store import InMemoryMemoryStore
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry
from tests.engine_support import FakeLLM as FakeLLM


@pytest.fixture(autouse=True)
def _permission_level(monkeypatch):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")


def _superuser_registry(*user_ids: str):
    return SkillRegistry(permission_checker=PermissionChecker(superusers=set(user_ids)))


class TestDuplicateToolCallIds:
    """同一响应内重复 tool_call id 不得让写工具执行两次（#232）。"""

    @staticmethod
    def _engine(tool_calls):
        calls = []

        async def write_tool():
            calls.append("write")
            return "written"

        reg = _superuser_registry("u1")
        reg.register("write_tool", "write", {"type": "object"}, read_only=False)(
            write_tool
        )
        llm = FakeLLM(
            [
                {"choices": [{"message": {"content": "", "tool_calls": tool_calls}}]},
                {"choices": [{"message": {"content": "done"}}]},
            ]
        )
        return AgentEngine(llm, reg, InMemoryMemoryStore()), calls, llm

    @pytest.mark.asyncio
    async def test_duplicate_id_same_args_executes_once(self):
        tc = {
            "id": "dup-1",
            "type": "function",
            "function": {"name": "write_tool", "arguments": "{}"},
        }
        engine, calls, llm = self._engine([tc, dict(tc)])
        reply = await engine.run({"user_id": "u1"}, "写两次？")
        assert reply == "done"
        assert calls == ["write"], "同 id 同参只应执行一次"
        tool_msgs = [m for m in llm.calls[1]["messages"] if m.get("role") == "tool"]
        assert len(tool_msgs) == 1 and tool_msgs[0]["tool_call_id"] == "dup-1"
        session = await engine.memory.resolve_session("u1", None)
        history = await engine.memory.get_history(session)
        assert sum(1 for m in history if m.get("role") == "tool") == 1
        assistant = next(
            m for m in history if m.get("role") == "assistant" and m.get("tool_calls")
        )
        assert [t["id"] for t in assistant["tool_calls"]] == ["dup-1"]

    @pytest.mark.asyncio
    async def test_duplicate_id_conflicting_args_is_rejected(self):
        calls = []

        async def write_tool(**kwargs):
            calls.append(kwargs)
            return "written"

        reg = _superuser_registry("u1")
        reg.register("write_tool", "write", {"type": "object"}, read_only=False)(
            write_tool
        )
        tc1 = {
            "id": "dup-2",
            "type": "function",
            "function": {"name": "write_tool", "arguments": '{"n": 1}'},
        }
        tc2 = {
            "id": "dup-2",
            "type": "function",
            "function": {"name": "write_tool", "arguments": '{"n": 2}'},
        }
        llm = FakeLLM(
            [
                {"choices": [{"message": {"content": "", "tool_calls": [tc1, tc2]}}]},
                {"choices": [{"message": {"content": "done"}}]},
            ]
        )
        engine = AgentEngine(llm, reg, InMemoryMemoryStore())
        await engine.run({"user_id": "u1"}, "冲突")
        assert calls == [{"n": 1}], "冲突重复 id 不得把第二个参数也执行掉"
        tool_msgs = [m for m in llm.calls[1]["messages"] if m.get("role") == "tool"]
        assert len(tool_msgs) == 1


class TestReadOnlyToolParallel:
    """一步内全部只读工具并行执行；含副作用工具保持串行（审查 C3 回归）。

    并行判据 fail-closed：任何未标记 read_only 的调用让整步退回串行。
    结果与历史回填一律按声明顺序，行为对 LLM 透明。
    """

    @staticmethod
    def _make_registry(recorder):
        import asyncio

        reg = _superuser_registry("u1")

        def add(name, read_only):
            async def handler():
                recorder.append(("start", name))
                await asyncio.sleep(0.05)
                recorder.append(("end", name))
                return f"{name}-ok"

            reg.register(name, name, {"type": "object"}, read_only=read_only)(handler)

        add("ra", True)
        add("rb", True)
        add("side_effect", False)
        return reg

    @staticmethod
    def _tool_calls(*names):
        return [
            {"id": f"c{i}", "function": {"name": n, "arguments": "{}"}}
            for i, n in enumerate(names, 1)
        ]

    @pytest.mark.asyncio
    async def test_readonly_calls_run_concurrently(self):
        recorder = []
        reg = self._make_registry(recorder)
        llm = FakeLLM(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": self._tool_calls("ra", "rb"),
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "done"}}]},
            ]
        )
        engine = AgentEngine(llm, reg, InMemoryMemoryStore())
        import time as _t

        t0 = _t.monotonic()
        reply = await engine.run({"user_id": "u1"}, "并行调用两个只读工具")
        elapsed = _t.monotonic() - t0
        assert reply == "done"
        # 两个 start 都在任何 end 之前 = 真并行
        assert recorder[:2] == [("start", "ra"), ("start", "rb")], recorder
        assert elapsed < 0.1, f"串行会 ≥0.1s，实测 {elapsed:.3f}s"

    @pytest.mark.asyncio
    async def test_side_effect_tool_forces_sequential(self):
        recorder = []
        reg = self._make_registry(recorder)
        llm = FakeLLM(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": self._tool_calls("ra", "side_effect"),
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "done"}}]},
            ]
        )
        engine = AgentEngine(llm, reg, InMemoryMemoryStore())
        await engine.run({"user_id": "u1"}, "混有副作用工具")
        assert recorder == [
            ("start", "ra"),
            ("end", "ra"),
            ("start", "side_effect"),
            ("end", "side_effect"),
        ], recorder

    @pytest.mark.asyncio
    async def test_results_replay_in_declaration_order(self):
        """并行执行后，tool 消息仍按 tool_calls 声明顺序回填。"""
        recorder = []
        reg = self._make_registry(recorder)
        llm = FakeLLM(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": self._tool_calls("rb", "ra"),
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "done"}}]},
            ]
        )
        engine = AgentEngine(llm, reg, InMemoryMemoryStore())
        await engine.run({"user_id": "u1"}, "顺序保持")
        tool_msgs = [
            m["content"] for m in llm.calls[1]["messages"] if m.get("role") == "tool"
        ]
        assert tool_msgs == ["rb-ok", "ra-ok"], tool_msgs


class TestEmptyToolCallsProjectedOut:
    """空 tool_calls: [] 不得进入上游 messages（_valid_tool_calls([]) 恒真漏过）。"""

    def test_project_history_drops_empty_tool_calls(self):
        from agentcore.loop.engine import _project_history

        out = _project_history(
            [
                {"role": "user", "content": "hi"},
                {"role": "assistant", "content": "", "tool_calls": []},
                {"role": "assistant", "content": "done"},
            ]
        )
        assert all("tool_calls" not in m for m in out), out
        assert len(out) == 3


class TestMalformedToolCallSurvives:
    """畸形 tool_call 只损失该次调用，不杀整回合。"""

    @pytest.mark.asyncio
    async def test_dirty_tool_calls_are_not_stored_or_sent_upstream(self):
        llm = FakeLLM(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {"id": "c1", "function": None},
                                    {"id": "c2"},
                                    "not-even-a-dict",
                                    {"id": 3, "function": {"name": "calc"}},
                                    {"id": "c4", "function": {"name": ""}},
                                    {"id": "c5", "function": {"name": 7}},
                                    {
                                        "id": "c6",
                                        "function": {"name": "calc", "arguments": []},
                                    },
                                ],
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "撑过去了"}}]},
            ]
        )
        engine = AgentEngine(llm, SkillRegistry(), InMemoryMemoryStore())
        reply = await engine.run({"user_id": "u1"}, "随便说点什么")
        assert reply == "撑过去了", "全非法 tool_calls 应按无工具处理"
        assert all(m.get("role") != "tool" for m in llm.calls[1]["messages"]), (
            "不得生成缺 id 的 tool 响应"
        )
        assert all("tool_calls" not in m for m in llm.calls[1]["messages"]), (
            "非法 tool_calls 不得发往上游"
        )
        session = await engine.memory.resolve_session("u1", None)
        stored = await engine.memory.get_history(session)
        assert [m["role"] for m in stored] == ["user", "assistant"]
        assert all("tool_calls" not in m for m in stored)

    @pytest.mark.asyncio
    async def test_mixed_tool_calls_keep_only_valid_entries(self):
        valid = {
            "id": "c1",
            "type": "function",
            "function": {"name": "calc", "arguments": "{}"},
        }
        llm = FakeLLM(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    valid,
                                    {"id": "c2", "function": None},
                                    "not-even-a-dict",
                                ],
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "算完了"}}]},
            ]
        )
        skills = _superuser_registry("u1")

        async def calc(expr=""):
            return "2"

        skills.register("calc", "计算", {"type": "object"}, permission="public")(calc)
        engine = AgentEngine(llm, skills, InMemoryMemoryStore())
        assert await engine.run({"user_id": "u1"}, "算一下") == "算完了"
        tool_msgs = [m for m in llm.calls[1]["messages"] if m.get("role") == "tool"]
        assert len(tool_msgs) == 1
        upstream_calls = [
            m["tool_calls"]
            for m in llm.calls[1]["messages"]
            if m.get("role") == "assistant" and m.get("tool_calls")
        ]
        assert upstream_calls == [[valid]]
        session = await engine.memory.resolve_session("u1", None)
        stored = await engine.memory.get_history(session)
        assert stored[1]["tool_calls"] == [valid]


class TestTimingLogs:
    """LLM 步骤 / 工具调用 / 并行批次都要落耗时（「这一轮为什么慢」的排查入口）。

    断言"行里有数字"（正则），不断言绝对值——墙上时钟会变。
    """

    @pytest.fixture
    def engine(self):
        return AgentEngine(
            FakeLLM([]), _superuser_registry("111"), InMemoryMemoryStore()
        )

    @staticmethod
    def _tool_step(name: str, args: str = "{}") -> dict:
        return {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "function": {"name": name, "arguments": args},
                            }
                        ]
                    }
                }
            ]
        }

    @staticmethod
    def _final(text: str) -> dict:
        return {"choices": [{"message": {"content": text}}]}

    def test_format_duration_tiers(self):
        from agentcore.tz import format_duration

        assert format_duration(0.4231) == "0.42s"
        assert format_duration(12.345) == "12.35s"
        assert format_duration(65) == "1m05s"
        assert format_duration(3725) == "1h02m05s"
        # 时钟回拨/负耗时不得打出 "-0.01s"（日志里负数只会误导排查）
        assert format_duration(-3) == "0.00s"
        # L5（REVIEW-6745556..d730827）：inf 转 int 抛 OverflowError，兜 0
        assert format_duration(float("inf")) == "0.00s"

    @pytest.mark.asyncio
    async def test_step_and_skill_logs_carry_durations(self, engine, caplog):
        engine.llm.responses.extend(
            [self._tool_step("calc", '{"expr": "1+1"}'), self._final("2")]
        )

        async def calc(expr=""):
            return "2"

        engine.skills.register("calc", "计算", {"type": "object"}, permission="public")(
            calc
        )
        with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
            await engine.run({"user_id": "111"}, "算一下 1+1")

        assert re.search(
            r"LLM step 0: \d+\.\d{2}s \| .*tool_calls=\['calc'\]", caplog.text
        )
        assert re.search(r"LLM step 1: \d+\.\d{2}s \| .*tool_calls=none", caplog.text)
        assert re.search(
            r"skill done: calc \(\d+\.\d{2}s\) -> ok, 1 chars", caplog.text
        )

    @pytest.mark.asyncio
    async def test_skill_error_path_still_logs_duration(self, engine, caplog):
        """handler 抛异常被 registry 兜成 uncertain 文案：
        非只读工具必须进入本轮熔断，耗时照落。"""
        engine.llm.responses.extend([self._tool_step("boom"), self._final("算了")])

        async def boom():
            raise RuntimeError("kaboom")

        engine.skills.register("boom", "炸", {"type": "object"}, permission="public")(
            boom
        )
        with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
            await engine.run({"user_id": "111"}, "炸一下")

        assert re.search(r"skill done: boom \(\d+\.\d{2}s\) -> uncertain", caplog.text)

    @pytest.mark.asyncio
    async def test_handler_error_text_is_ok_not_error(self, engine, caplog):
        """M-线2（REVIEW-6745556..d730827）：handler 正常返回的 "Error: …" 文案
        （run_shell 原样透传的命令输出、calc 约定错误）是**成功执行**——不得
        判 error 态，更不得把返回正文落进日志（docs「只记字符数」口径）。"""
        engine.llm.responses.extend([self._tool_step("sh"), self._final("好")])

        async def sh():
            return "Error: missing module named_x\nTraceback …"

        engine.skills.register("sh", "壳", {"type": "object"}, permission="public")(sh)
        with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
            await engine.run({"user_id": "111"}, "跑一下")

        assert re.search(
            r"skill done: sh \(\d+\.\d{2}s\) -> ok, \d+ chars", caplog.text
        )
        assert "missing module named_x" not in caplog.text

    @pytest.mark.asyncio
    async def test_step_log_content_truncated(self, engine, caplog):
        """L6（REVIEW-6745556..d730827）：LLM step 行的 content 截 200 字，
        与 [msg]/[reply] 同口径（模型全文不进日志落盘）。"""
        long_text = "长" * 500
        engine.llm.responses.append(self._final(long_text))
        with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
            await engine.run({"user_id": "111"}, "说段长的")
        m = re.search(
            r"LLM step 0: \d+\.\d{2}s \| content=(.*) \| tool_calls", caplog.text
        )
        assert m, caplog.text
        assert len(m.group(1)) <= 210  # %r 引号 + 200 字上限的余量
        assert "长" * 201 not in caplog.text

    @pytest.mark.asyncio
    async def test_content_switch_redacts_step_and_skill_args(
        self, engine, caplog, monkeypatch
    ):
        """M5（REVIEW-ee39c8e..e55cab5）：AGENT_LOG_CONTENT=0 时引擎侧也不落正文——
        LLM 输出与技能参数此前绕过适配层的开关。"""
        monkeypatch.setenv("AGENT_LOG_CONTENT", "0")
        engine.llm.responses.extend(
            [
                self._tool_step("calc", '{"expr": "机密表达式"}'),
                self._final("机密回答"),
            ]
        )

        async def calc(expr=""):
            return "2"

        engine.skills.register("calc", "计算", {"type": "object"}, permission="public")(
            calc
        )
        with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
            await engine.run({"user_id": "111"}, "算一下")

        assert "机密表达式" not in caplog.text
        assert "机密回答" not in caplog.text
        assert re.search(r"skill call: calc <len=\d+>", caplog.text)
        assert re.search(r"content='<len=\d+>'", caplog.text)

    @pytest.mark.asyncio
    async def test_execute_raising_path_still_logs_duration(
        self, engine, caplog, monkeypatch
    ):
        """registry.execute 自身抛（非 handler 内异常）也不能把耗时日志吞掉。"""
        engine.llm.responses.extend([self._tool_step("calc"), self._final("算了")])

        async def calc(expr=""):
            return "2"

        engine.skills.register("calc", "计算", {"type": "object"}, permission="public")(
            calc
        )

        async def explode(*a, **k):
            raise RuntimeError("transport down")

        monkeypatch.setattr(engine.skills, "execute", explode)
        with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
            reply = await engine.run({"user_id": "111"}, "算一下")

        assert reply == "算了"  # 异常被折成工具结果，不炸掉整轮
        assert re.search(
            r"skill done: calc \(\d+\.\d{2}s\) -> error: Error: tool 执行异常（RuntimeError）",
            caplog.text,
        )

    @pytest.mark.asyncio
    async def test_parallel_batch_logs_duration(self, engine, caplog):
        step = {
            "choices": [
                {
                    "message": {
                        "tool_calls": [
                            {
                                "id": "c1",
                                "function": {"name": "a", "arguments": "{}"},
                            },
                            {
                                "id": "c2",
                                "function": {"name": "b", "arguments": "{}"},
                            },
                        ]
                    }
                }
            ]
        }
        engine.llm.responses.extend([step, self._final("好")])

        async def a():
            return "A"

        async def b():
            return "B"

        for name, fn in (("a", a), ("b", b)):
            engine.skills.register(
                name, name, {"type": "object"}, permission="public", read_only=True
            )(fn)
        with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
            await engine.run({"user_id": "111"}, "一起做")

        assert re.search(r"parallel read-only tools: \['a', 'b'\]", caplog.text)
        # 批次总耗时单独一行：与各工具耗时并列，才能看出并发省了多少
        assert re.search(r"parallel batch: \['a', 'b'\] \(\d+\.\d{2}s\)", caplog.text)


class TestSameCallFuse:
    """同一个工具调用反复失败/反复重复时提前中止。

    2026-10-23 线上：模型连打 6 次 `send_markdown_file {}`（缺参数），一路空转到
    max_iterations=8，用户等 40–50 秒才拿到「想太久了」。这里按签名熔断：
    失败 2 次 / 重复 4 次就停，并把失败原因带回。
    """

    @staticmethod
    def _call(name, args=None, call_id="c1"):
        return {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": call_id,
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": json.dumps(args or {}),
                                },
                            }
                        ],
                    }
                }
            ]
        }

    @pytest.mark.asyncio
    async def test_missing_params_aborts_at_second_failure(self):
        """复现线上场景：缺必填参数的同类调用，第 2 次就停（不是第 8 次）。"""
        llm = FakeLLM([self._call("send_markdown_file") for _ in range(8)])
        engine = AgentEngine(llm, _superuser_registry("1"), InMemoryMemoryStore())

        @engine.skills.register(
            "send_markdown_file",
            "send",
            {
                "type": "object",
                "properties": {"path": {"type": "string"}},
                "required": ["path"],
            },
            permission="public",
        )
        async def _send(path: str = "", user_id: str = "", group_id: str = ""):
            return "ok"

        reply = await engine.run({"user_id": "1"}, "发文件")
        assert len(llm.calls) == 2, f"应在第 2 次失败后停，实际调了 {len(llm.calls)} 次"
        assert "失败" in reply and "send_markdown_file" in reply

    @pytest.mark.asyncio
    async def test_different_args_are_not_treated_as_repeat(self):
        """换参数重试是正常行为：参数不同 → 签名不同，不熔断。"""
        llm = FakeLLM(
            [self._call("no_such_a"), self._call("no_such_b"), self._call("no_such_c")]
            + [{"choices": [{"message": {"content": "好了"}}]}]
        )
        engine = AgentEngine(llm, _superuser_registry("1"), InMemoryMemoryStore())
        reply = await engine.run({"user_id": "1"}, "试试")
        # 三个都是 unknown（各自 1 次，未达 _MAX_UNKNOWN_CALLS=3 的 > 阈值）
        assert reply == "好了"

    @pytest.mark.asyncio
    async def test_identical_call_repeat_cap(self):
        """handler 层返回非模板错误时也算重复：同签名第 4 次停。"""
        llm = FakeLLM(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": f"c{i}",
                                        "type": "function",
                                        "function": {
                                            "name": "slow_tool",
                                            "arguments": "{}",
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                }
                for i in range(8)
            ]
        )
        engine = AgentEngine(llm, _superuser_registry("1"), InMemoryMemoryStore())

        @engine.skills.register(
            "slow_tool", "t", {"type": "object", "properties": {}}, permission="public"
        )
        async def _slow(user_id: str = "", group_id: str = ""):
            return "还在跑"  # 成功返回，但一直没答案

        reply = await engine.run({"user_id": "1"}, "跑一下")
        assert len(llm.calls) == 4
        assert "重复" in reply

    @pytest.mark.asyncio
    async def test_parallel_same_step_not_counted_as_retry(self):
        """同一步里的多个坏调用是一次失误，不是重试多次（防误杀）。"""
        llm = FakeLLM(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {"id": "c1", "function": None},
                                    {"id": "c2"},
                                ],
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "撑过去了"}}]},
            ]
        )
        engine = AgentEngine(llm, _superuser_registry("1"), InMemoryMemoryStore())
        assert await engine.run({"user_id": "1"}, "x") == "撑过去了"


class TestImageDeliveryBudget:
    """图片单轮成功投递预算（2027-01-02 线上事故）。

    摘要 cron 同一轮连续 17 次调用 ``render_text_image``：每次正文都被模型重新
    改写（参数签名各不相同，躲过 ``_MAX_IDENTICAL_CALLS``），14 次工具回执都是
    ``IMAGE_OK`` 仍继续调用，双目标实际发出 34 张图。这里按成功投递次数设单轮
    上限：达到上限后移除图片工具 schema，继续调用则拒绝并中止循环。
    """

    @staticmethod
    def _call(name, args, call_id):
        return {
            "choices": [
                {
                    "message": {
                        "content": "",
                        "tool_calls": [
                            {
                                "id": call_id,
                                "type": "function",
                                "function": {
                                    "name": name,
                                    "arguments": json.dumps(args, ensure_ascii=False),
                                },
                            }
                        ],
                    }
                }
            ]
        }

    @staticmethod
    def _image_registry(calls):
        reg = _superuser_registry("1")

        def add(name):
            schema = {
                "type": "object",
                "properties": {"content": {"type": "string"}},
                "required": ["content"],
            }

            @reg.register(name, "img", schema, permission="public")
            async def _render(content: str = "", **kwargs):
                calls.append((name, content))
                return "IMAGE_OK: 图片已发送到 2 个目标（private:1=sent；group:2=sent）"

        add("render_text_image")
        add("render_pivot_image")
        return reg

    @pytest.mark.asyncio
    async def test_changing_content_cannot_bypass_delivery_cap(self):
        executed: list[tuple[str, str]] = []
        reg = self._image_registry(executed)
        llm = FakeLLM(
            [
                self._call("render_text_image", {"content": f"第{i}版摘要"}, f"c{i}")
                for i in range(8)
            ]
            + [{"choices": [{"message": {"content": "好了"}}]}]
        )
        engine = AgentEngine(llm, reg, InMemoryMemoryStore())

        reply = await engine.run({"user_id": "1"}, "生成今天的摘要")

        assert [content for _, content in executed] == [
            "第0版摘要",
            "第1版摘要",
            "第2版摘要",
        ], "同一轮最多执行 3 次图片投递，后续改写正文不得再发图"
        assert "上限" in reply
        assert len(llm.calls) == 5, "3 次成功 + 2 次超限拒绝后应中止，不再空转"

    @pytest.mark.asyncio
    async def test_cap_is_shared_across_image_skills_and_then_finalizes(self):
        executed: list[tuple[str, str]] = []
        reg = self._image_registry(executed)
        llm = FakeLLM(
            [
                self._call("render_text_image", {"content": "图一"}, "c0"),
                self._call("render_text_image", {"content": "图二"}, "c1"),
                self._call("render_pivot_image", {"content": "表一"}, "c2"),
                self._call("render_pivot_image", {"content": "表二"}, "c3"),
                {"choices": [{"message": {"content": "完成"}}]},
            ]
        )
        engine = AgentEngine(llm, reg, InMemoryMemoryStore())

        reply = await engine.run({"user_id": "1"}, "做图")

        assert reply == "完成"
        assert executed == [
            ("render_text_image", "图一"),
            ("render_text_image", "图二"),
            ("render_pivot_image", "表一"),
        ], "两个图片技能共享单轮投递预算，第 4 张应被拒绝"
        tool_msgs = [m for m in llm.calls[-1]["messages"] if m.get("role") == "tool"]
        assert "上限" in tool_msgs[-1]["content"]

    @pytest.mark.asyncio
    async def test_failed_render_result_does_not_consume_delivery_budget(self):
        executed: list[tuple[str, str]] = []
        reg = _superuser_registry("1")

        @reg.register(
            "render_text_image",
            "img",
            {"type": "object", "properties": {"content": {"type": "string"}}},
            permission="public",
        )
        async def _render_fallback(content: str = "", **kwargs):
            executed.append(("render_text_image", content))
            return "[图片渲染失败：没有可用的中文字体，返回文本内容]\n正文"

        llm = FakeLLM(
            [
                self._call("render_text_image", {"content": f"第{i}版"}, f"c{i}")
                for i in range(4)
            ]
            + [{"choices": [{"message": {"content": "好了"}}]}]
        )
        engine = AgentEngine(llm, reg, InMemoryMemoryStore())

        reply = await engine.run({"user_id": "1"}, "生成摘要")

        assert reply == "好了"
        assert len(executed) == 4, "未成功投递的降级文本不占用图片投递预算"
        assert len(llm.calls) == 5


# ---------------------------------------------------------------- F4
# tool-loop 里 assistant.tool_calls 的 append 失败不得杀掉整回合


class _FailingAppendStore(InMemoryMemoryStore):
    """append 第一次（assistant.tool_calls）抛错，之后恢复正常。"""

    def __init__(self):
        super().__init__()
        self.failed = False

    async def append_message(self, session_id, role, content, **kwargs):
        # 只让 assistant.tool_calls 那次失败：模拟 PG 在该点抖动
        if role == "assistant" and kwargs.get("tool_calls"):
            self.failed = True
            raise RuntimeError("db down")
        return await super().append_message(session_id, role, content, **kwargs)


class TestToolCallAppendFailure:
    """F4（REVIEW 2026-11-02）。"""

    @pytest.mark.asyncio
    async def test_tool_call_append_failure_does_not_kill_turn(self):
        """append assistant.tool_calls 失败时，回合必须继续跑完并给出回答。"""
        llm = FakeLLM(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c1",
                                        "type": "function",
                                        "function": {
                                            "name": "probe_tool",
                                            "arguments": "{}",
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
                {
                    "choices": [{"message": {"content": "查完了，一切正常"}}],
                },
            ]
        )
        store = _FailingAppendStore()
        engine = AgentEngine(llm, _superuser_registry("1"), store)

        @engine.skills.register(
            "probe_tool", "t", {"type": "object", "properties": {}}, permission="public"
        )
        async def _probe(user_id: str = "", group_id: str = ""):
            return "探针正常"

        reply = await engine.run({"user_id": "1"}, "跑一下探针")
        assert reply == "查完了，一切正常", "append 失败不得让整回合白跑"
        assert store.failed is True, "前提：append 确实失败过一次"

    @pytest.mark.asyncio
    async def test_tool_result_still_recorded_after_append_failure(self):
        """失败的那条 assistant 落不了库，但后续 append 必须恢复（不静默全丢）。"""
        llm = FakeLLM(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "content": "",
                                "tool_calls": [
                                    {
                                        "id": "c1",
                                        "type": "function",
                                        "function": {
                                            "name": "probe_tool",
                                            "arguments": "{}",
                                        },
                                    }
                                ],
                            }
                        }
                    ]
                },
                {
                    "choices": [{"message": {"content": "好了"}}],
                },
            ]
        )
        store = _FailingAppendStore()
        engine = AgentEngine(llm, _superuser_registry("1"), store)

        @engine.skills.register(
            "probe_tool", "t", {"type": "object", "properties": {}}, permission="public"
        )
        async def _probe(user_id: str = "", group_id: str = ""):
            return "探针正常"

        await engine.run({"user_id": "1"}, "跑一下")
        msgs = store.messages.get("1", [])
        roles = [m["role"] for m in msgs]
        assert "tool" in roles, "append 恢复后 tool 结果必须照常入库"
        assert "assistant" in roles, "assistant 正文也必须入库"
