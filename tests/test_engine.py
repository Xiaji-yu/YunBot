"""AgentEngine 核心回合流程（TestAgentEngine）及配置健壮性、中止写回、会话覆盖解析。

历史/摘要、围栏、工具调用、权限、提示词形态分别见 test_engine_history.py /
test_engine_fences.py / test_engine_tools.py / test_engine_permissions.py /
test_engine_prompt.py。公共替身 ``FakeLLM`` / ``FakeEmbedding`` 见 ``tests/engine_support.py``。"""

import asyncio
import logging
import re

import pytest

from agentcore.loop.engine import AgentEngine, _search_result_ok
from agentcore.memory.store import InMemoryMemoryStore
from agentcore.skills.manifest import SkillManifest
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry
from tests.engine_support import FakeEmbedding as FakeEmbedding
from tests.engine_support import FakeLLM as FakeLLM


@pytest.fixture(autouse=True)
def _permission_level(monkeypatch):
    monkeypatch.setenv("AGENT_PERMISSION_LEVEL", "medium")


def _superuser_registry(*user_ids: str):
    """引擎测试显式隔离身份白名单，不依赖运行机器的 SUPERUSERS。"""
    return SkillRegistry(permission_checker=PermissionChecker(superusers=set(user_ids)))


class TestAgentEngine:
    @pytest.fixture
    def engine(self):
        llm = FakeLLM([])
        # cron:j1 是本文件的合成超管身份，用于验证联网策略；真实 cron 的
        # 非超管轮次不能获得技能，由 TestEngineSkillAccessDenied 锁定。
        skills = _superuser_registry("1", "111", "cron:j1")
        memory = InMemoryMemoryStore()
        return AgentEngine(llm, skills, memory)

    @pytest.mark.asyncio
    async def test_simple_reply(self, engine):
        engine.llm.responses.append({"choices": [{"message": {"content": "hello"}}]})
        reply = await engine.run({"user_id": "111"}, "hi")
        assert reply == "hello"
        assert len(engine.llm.calls) == 1

    @pytest.mark.asyncio
    async def test_remembered_counts_only_successful_writes(
        self, engine, monkeypatch, caplog
    ):
        import logging

        async def extract(_llm, _message):
            return ["事实甲", "事实乙"]

        monkeypatch.setattr(
            "agentcore.memory.facts.extract_facts_from_message", extract
        )
        results = iter([True, False])

        async def save_fact(*args, **kwargs):
            return next(results)

        monkeypatch.setattr(engine.memory, "save_fact", save_fact)
        engine.embedding = FakeEmbedding()
        sid = await engine.memory.resolve_session("111", None)
        with caplog.at_level(logging.INFO, logger="agentcore.loop.engine"):
            await engine._remember_facts("111", sid, "记住两条事实")
        assert "remembered 1 new fact(s)" in caplog.text
        assert "remembered 2 new fact(s)" not in caplog.text

    @pytest.mark.asyncio
    async def test_fact_extraction_respects_chat_budget(self, engine, monkeypatch):
        """#235：每日硬预算耗尽后不得继续调用事实抽取模型。"""
        import agentcore.loop.engine as eng

        calls = []

        async def extract(_llm, _message):
            calls.append(_message)
            return []

        class _Denied:
            def reserve_chat(self):
                return False, None

            def chat_blocked(self):
                return True, "（今日 LLM 预算已用完）"

            def release_chat(self, _handle):
                pass

        monkeypatch.setattr(
            "agentcore.memory.facts.extract_facts_from_message", extract
        )
        monkeypatch.setattr(eng, "get_budget", lambda: _Denied())
        engine.embedding = FakeEmbedding()
        await engine._remember_facts("111", "s1", "记住我喜欢猫")
        assert calls == [], "预算拒绝时不得调用事实抽取"

    @pytest.mark.asyncio
    async def test_hard_gate_blocks_at_entry(self, engine, monkeypatch):
        """预算硬闸在入口拦截：一次 LLM 都不该发（REVIEW-bbd8913..f6dffcc.md M1）。"""
        import agentcore.loop.engine as eng

        class _Blocked:
            def chat_blocked(self):
                return True, "（今日 LLM 预算已用完）"

        monkeypatch.setattr(eng, "get_budget", lambda: _Blocked())
        reply = await engine.run({"user_id": "1"}, "hi")
        assert reply == "（今日 LLM 预算已用完）"
        assert engine.llm.calls == []

    @pytest.mark.asyncio
    async def test_hard_gate_cron_returns_empty_not_reason(self, engine, monkeypatch):
        """线2-L4（REVIEW-63f9444..858afcc）：cron 无人值守轮次被预算硬闸拦截时
        返回空串（cron 记 failed 不投递），不把「预算用尽」系统文案发到群。"""
        import agentcore.loop.engine as eng

        class _Blocked:
            def chat_blocked(self):
                return True, "（今日 LLM 预算已用完）"

        monkeypatch.setattr(eng, "get_budget", lambda: _Blocked())
        reply = await engine.run(
            {"user_id": "cron:j1", "route_override": "cron:j1"}, "hi"
        )
        assert reply == "", "无人值守通道不得投递预算文案"
        assert engine.llm.calls == []

    @pytest.mark.asyncio
    @pytest.mark.parametrize("failure", ["exception", "empty_choices"])
    async def test_unattended_llm_failure_returns_empty_not_error_text(
        self, engine, failure
    ):
        class _RaisingLLM:
            async def chat(self, messages, tools=None, max_tokens=None):
                raise RuntimeError("upstream down")

        if failure == "exception":
            engine.llm = _RaisingLLM()
        else:
            engine.llm = FakeLLM([{"choices": []}])
        reply = await engine.run({"user_id": "cron:j1", "unattended": True}, "hi")
        assert reply == "", "无人值守失败不得把错误文案当正文投递"
        assert "LLM 调用失败" not in reply and "LLM 返回空响应" not in reply

        interactive = FakeLLM([] if failure == "exception" else [{"choices": []}])
        if failure == "exception":

            class _RaisingLLM2:
                async def chat(self, messages, tools=None, max_tokens=None):
                    raise RuntimeError("upstream down")

            interactive = _RaisingLLM2()
        engine.llm = interactive
        text = await engine.run({"user_id": "111"}, "hi")
        assert "LLM" in text and ("失败" in text or "空响应" in text)

    @pytest.mark.asyncio
    async def test_unattended_turn_skips_growth(self, engine):
        """M3（REVIEW-63f9444..858afcc）：无人值守轮次不触发成长回顾。

        旧实现以目标 id 记 growth：私聊目标的 cron 轮次把无人值守产物写进
        真实用户的 persona_growth，本人正常私聊即召回。
        """
        calls: list[tuple[str, str]] = []

        class _Growth:
            async def maybe_trigger(self, user_id, session_id):
                calls.append((user_id, session_id))

        engine.growth = _Growth()
        engine.llm.responses.append({"choices": [{"message": {"content": "ok"}}]})
        await engine.run({"user_id": "u1"}, "hi")
        assert calls, "普通轮次仍要触发成长计数"

        calls.clear()
        engine.llm.responses.append({"choices": [{"message": {"content": "ok"}}]})
        await engine.run({"user_id": "cron:j1", "unattended": True}, "hi")
        assert calls == [], "无人值守轮次不得触发成长计数"

    @pytest.mark.asyncio
    async def test_unattended_final_answer_after_step_limit_skips_growth(self):
        calls = []

        class _Growth:
            async def maybe_trigger(self, user_id, session_id):
                calls.append((user_id, session_id))

        async def calc(expr=""):
            return "2"

        llm = FakeLLM(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "c1",
                                        "function": {"name": "calc", "arguments": "{}"},
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "收尾答案"}}]},
            ]
        )
        skills = _superuser_registry("cron:j1")
        skills.register("calc", "计算", {"type": "object"}, permission="public")(calc)
        engine = AgentEngine(llm, skills, InMemoryMemoryStore(), {"max_iterations": 1})
        engine.growth = _Growth()
        reply = await engine.run({"user_id": "cron:j1", "unattended": True}, "算一下")
        assert reply == "收尾答案", "无人值守轮次不得附加交互式操作提示"
        assert "调大 agent.max_iterations" not in reply
        assert calls == []

    @pytest.mark.asyncio
    async def test_hard_gate_rechecked_inside_tool_loop(self, engine, monkeypatch):
        """M1：入口放行后中途越过预算，必须在下一步**中止**，而不是把 max_iterations 打完。"""
        import agentcore.loop.engine as eng

        class _CountingBudget:
            def __init__(self):
                self.calls = 0

            def chat_blocked(self):
                self.calls += 1
                return self.calls > 1, "（今日 LLM 预算已用完）"

        budget = _CountingBudget()  # 必须复用同一实例，否则计数器每次调用都归零
        monkeypatch.setattr(eng, "get_budget", lambda: budget)
        engine.llm.responses.append(
            {
                "choices": [
                    {
                        "message": {
                            "tool_calls": [
                                {
                                    "id": "call_1",
                                    "function": {
                                        "name": "calc",
                                        "arguments": '{"expr": "1+1"}',
                                    },
                                }
                            ]
                        }
                    }
                ]
            }
        )
        reply = await engine.run({"user_id": "1"}, "算一下")
        assert reply == "（今日 LLM 预算已用完）"
        assert len(engine.llm.calls) == 1  # 第 2 步被闸门拦下，未继续调用

    @pytest.mark.asyncio
    async def test_concurrent_turns_cannot_both_enter_llm_over_budget(
        self, monkeypatch, tmp_path
    ):
        """M6：两个并发轮次不能都在 used=0 时通过硬闸并累计超限。"""
        import agentcore.loop.engine as eng
        from agentcore.budget import CostBudget

        budget = CostBudget(root=tmp_path, daily_tokens=100, enforce=True)
        monkeypatch.setattr(eng, "get_budget", lambda: budget)
        started = asyncio.Event()
        release = asyncio.Event()

        class BlockingLLM:
            def __init__(self):
                self.calls = 0

            async def chat(self, messages, tools=None, max_tokens=None):
                self.calls += 1
                started.set()
                await release.wait()
                budget.record("chat", prompt_tokens=60)
                return {"choices": [{"message": {"content": "ok"}}]}

        llm = BlockingLLM()
        engine = AgentEngine(
            llm, SkillRegistry(), InMemoryMemoryStore(), {"extract_facts": False}
        )
        first = asyncio.create_task(engine.run({"user_id": "1"}, "第一问"))
        await asyncio.wait_for(started.wait(), timeout=1)
        try:
            second = asyncio.create_task(engine.run({"user_id": "2"}, "第二问"))
            reply = await asyncio.wait_for(second, timeout=1)
            assert "预算" in reply
            assert llm.calls == 1, "第二个并发轮次不得进入 LLM"
        finally:
            release.set()
            await asyncio.gather(first, return_exceptions=True)

        assert budget.today()["total"] == 60

    @pytest.mark.asyncio
    async def test_cancelled_llm_call_releases_budget_reservation(
        self, monkeypatch, tmp_path
    ):
        """M6：取消必须释放预占，不能把后续轮次永久卡在硬闸。"""
        import agentcore.loop.engine as eng
        from agentcore.budget import CostBudget

        budget = CostBudget(root=tmp_path, daily_tokens=100, enforce=True)
        monkeypatch.setattr(eng, "get_budget", lambda: budget)
        started = asyncio.Event()

        class NeverFinishesLLM:
            async def chat(self, messages, tools=None, max_tokens=None):
                started.set()
                await asyncio.Event().wait()

        engine = AgentEngine(
            NeverFinishesLLM(),
            SkillRegistry(),
            InMemoryMemoryStore(),
            {"extract_facts": False},
        )
        task = asyncio.create_task(engine.run({"user_id": "1"}, "第一问"))
        await asyncio.wait_for(started.wait(), timeout=1)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        ok, handle = budget.reserve_chat()
        assert ok and handle is not None
        budget.release_chat(handle)

    @pytest.mark.asyncio
    async def test_llm_chat_receives_session_context(self):
        """工具循环里的每次 LLM 调用都带上同一会话标识（OpenCode Go 路由用）。"""
        from agentcore.llm.client import current_llm_session

        seen = []

        class _CaptureLLM:
            def __init__(self):
                self.responses = [
                    {
                        "choices": [
                            {
                                "message": {
                                    "tool_calls": [
                                        {
                                            "id": "call_1",
                                            "function": {
                                                "name": "calc",
                                                "arguments": '{"expr": "1+1"}',
                                            },
                                        }
                                    ]
                                }
                            }
                        ]
                    },
                    {"choices": [{"message": {"content": "2"}}]},
                ]

            async def chat(self, messages, tools=None, max_tokens=None):
                seen.append(current_llm_session.get())
                return self.responses.pop(0)

        async def calc(expr=""):
            return "2"

        memory = InMemoryMemoryStore()
        skills = _superuser_registry("111")
        skills.register("calc", "计算", {"type": "object"}, permission="public")(calc)
        engine = AgentEngine(_CaptureLLM(), skills, memory, {"extract_facts": False})
        sid = await memory.resolve_session("111", None)
        reply = await engine.run({"user_id": "111"}, "算一下 1+1")
        assert reply == "2"
        assert seen == [sid, sid]

    @pytest.mark.asyncio
    async def test_tool_call_loop(self, engine):
        engine.llm.responses.extend(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "call_1",
                                        "function": {
                                            "name": "calc",
                                            "arguments": '{"expr": "1+1"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "结果是 2"}}]},
            ]
        )

        async def calc(expr=""):
            return "2"

        engine.skills.register("calc", "计算", {"type": "object"}, permission="public")(
            calc
        )

        reply = await engine.run({"user_id": "111"}, "算一下 1+1")
        assert reply == "结果是 2"
        assert len(engine.llm.calls) == 2

    @pytest.mark.asyncio
    async def test_search_policy_prompt_for_cron_only(self, engine):
        required = engine._build_system_prompt(
            {
                "user_id": "cron:j1",
                "search_policy": "required",
                "search_policy_reason": "任务涉及最新或外部时效信息",
            }
        )
        assert "定时任务·必须联网" in required
        assert "至少成功调用一次 search_web 或 search_multi" in required
        assert "定时任务联网判定理由：任务涉及最新或外部时效信息" in required

        auto = engine._build_system_prompt(
            {"user_id": "cron:j1", "search_policy": "auto"}
        )
        assert "定时任务·智能联网" in auto
        assert "纯文件投递" in auto and "不要联网" in auto

        off = engine._build_system_prompt(
            {"user_id": "cron:j1", "search_policy": "off"}
        )
        assert "定时任务·本地文件投递" in off
        assert "不要调用搜索工具" in off

        normal = engine._build_system_prompt({"user_id": "111"})
        assert "定时任务·" not in normal, "普通私聊不得注入 cron 联网策略"

    @pytest.mark.asyncio
    async def test_auto_search_policy_does_not_force_search(self, engine):
        """auto 任务由模型判断：本地任务可以直接收尾，不被强制联网纠偏。"""
        engine.llm.responses.append(
            {"choices": [{"message": {"content": "本地任务完成"}}]}
        )
        reply = await engine.run(
            {"user_id": "cron:j1", "search_policy": "auto"}, "执行本地脚本"
        )
        assert reply == "本地任务完成"
        assert len(engine.llm.calls) == 1

    @pytest.mark.asyncio
    async def test_off_search_policy_allows_file_delivery_without_search(self, engine):
        """纯文件投递任务不搜网，副作用工具可直接执行。"""
        engine.llm.responses.extend(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "f1",
                                        "function": {
                                            "name": "send_markdown_file",
                                            "arguments": '{"content": "文件正文"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "文件已发送"}}]},
            ]
        )
        sent: list[str] = []

        async def send_markdown_file(content="", filename="report.md"):
            sent.append(content)
            return "已发送"

        engine.skills.register(
            "send_markdown_file",
            "发送文件",
            {"type": "object"},
            permission="public",
        )(send_markdown_file)
        reply = await engine.run(
            {"user_id": "cron:j1", "search_policy": "off"}, "把备忘录文件发给我"
        )
        assert reply == "文件已发送"
        assert sent == ["文件正文"]
        assert len(engine.llm.calls) == 2

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool_name", ["search_web", "search_multi"])
    async def test_required_search_nudges_then_accepts_success(self, engine, tool_name):
        engine.llm.responses.extend(
            [
                {"choices": [{"message": {"content": "还没搜索就想收尾"}}]},
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "s1",
                                        "function": {
                                            "name": tool_name,
                                            "arguments": '{"query": "今日新闻"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "联网后的最终正文"}}]},
            ]
        )

        async def search_web(query="", max_results=None):
            return "- 今日新闻: https://example.com\n  今天发布"

        engine.skills.register(
            tool_name, "联网搜索", {"type": "object"}, permission="public"
        )(search_web)
        reply = await engine.run(
            {"user_id": "cron:j1", "search_policy": "required"}, "生成资讯摘要"
        )
        assert reply == "联网后的最终正文"
        assert len(engine.llm.calls) == 3
        assert any(
            m.get("role") == "user" and "强制联网尚未完成" in m.get("content", "")
            for m in engine.llm.calls[1]["messages"]
        ), "模型跳过搜索时必须收到纠偏提示"

    @pytest.mark.asyncio
    async def test_required_search_blocks_side_effects_until_search_succeeds(
        self, engine
    ):
        engine.llm.responses.extend(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "f1",
                                        "function": {
                                            "name": "send_markdown_file",
                                            "arguments": '{"content": "正文"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "s1",
                                        "function": {
                                            "name": "search_web",
                                            "arguments": '{"query": "今日新闻"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "联网后的最终正文"}}]},
            ]
        )
        sent: list[str] = []

        async def send_markdown_file(content="", filename="report.md"):
            sent.append(content)
            return "已发送"

        async def search_web(query="", max_results=None):
            return "- 今日新闻: https://example.com\n  今天发布"

        engine.skills.register(
            "send_markdown_file",
            "发送文件",
            {"type": "object"},
            permission="public",
        )(send_markdown_file)
        engine.skills.register(
            "search_web", "联网搜索", {"type": "object"}, permission="public"
        )(search_web)
        reply = await engine.run(
            {"user_id": "cron:j1", "search_policy": "required"}, "生成并发送资讯摘要"
        )
        assert reply == "联网后的最终正文"
        assert sent == [], "强制搜索完成前不得产生投递等副作用"

    @pytest.mark.asyncio
    async def test_required_search_allows_side_effect_later_in_same_batch(self, engine):
        """同一步先搜索成功时，后续副作用必须立即放行，不能等整批回填。"""
        engine.llm.responses.extend(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "s1",
                                        "function": {
                                            "name": "search_web",
                                            "arguments": '{"query": "今日新闻"}',
                                        },
                                    },
                                    {
                                        "id": "f1",
                                        "function": {
                                            "name": "send_markdown_file",
                                            "arguments": '{"content": "正文"}',
                                        },
                                    },
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "已完成"}}]},
            ]
        )
        sent: list[str] = []

        async def search_web(query="", max_results=None):
            return "- 今日新闻: https://example.com\n  今天发布"

        async def send_markdown_file(content="", filename="report.md"):
            sent.append(content)
            return "已发送"

        engine.skills.register(
            "search_web", "联网搜索", {"type": "object"}, permission="public"
        )(search_web)
        engine.skills.register(
            "send_markdown_file",
            "发送文件",
            {"type": "object"},
            permission="public",
        )(send_markdown_file)
        reply = await engine.run(
            {"user_id": "cron:j1", "search_policy": "required"}, "生成并发送资讯摘要"
        )
        assert reply == "已完成"
        assert sent == ["正文"]

    @pytest.mark.asyncio
    async def test_required_search_abort_closes_history(self, engine):
        """强制搜索未完成而熔断时仍要闭合历史，不能把 dangling tool 留给下一轮。"""
        engine.llm.responses.extend(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": f"c{i}",
                                        "function": {
                                            "name": "calc",
                                            "arguments": '{"expr": "1+1"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                }
                for i in range(4)
            ]
        )

        async def calc(expr=""):
            return "2"

        engine.skills.register(
            "calc", "计算", {"type": "object"}, permission="public", read_only=True
        )(calc)
        reply = await engine.run(
            {
                "user_id": "cron:j1",
                "session_override": "cron:j1",
                "route_override": "cron:j1",
                "search_policy": "required",
                "unattended": True,
            },
            "生成资讯摘要",
        )
        assert reply == ""
        session_id = await engine.memory.resolve_session("cron:j1", None)
        history, _summary, _timeline, unfinished = await engine._prepare_history(
            session_id
        )
        assert unfinished is False
        assert history[-1]["role"] == "assistant"
        assert "强制联网未完成" in history[-1]["content"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("tool_name", ["search_web", "search_multi"])
    @pytest.mark.parametrize(
        "failure_result",
        [
            "搜索功能已关闭（SEARCH_ENABLED=0）。",
            "搜索未配置：请先配置搜索源。",
            "所有搜索源均失败（3 个）：RuntimeError",
            "搜索超时（25s 内无源完成）。",
            "未找到相关结果。",
            "请提供至少一个查询词。",
            "- : \n  ",
            "多路搜索（1 个查询，去重后 1 条）：\n- : \n  ",
        ],
    )
    async def test_required_search_failure_never_counts_as_success(
        self, engine, failure_result, tool_name
    ):
        engine.llm.responses.extend(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "s1",
                                        "function": {
                                            "name": tool_name,
                                            "arguments": '{"query": "今日新闻"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "搜索失败也想收尾"}}]},
                {"choices": [{"message": {"content": "第二次仍不搜索"}}]},
                {"choices": [{"message": {"content": "第三次仍不搜索"}}]},
            ]
        )

        async def search_web(query="", max_results=None):
            return failure_result

        engine.skills.register(
            tool_name, "联网搜索", {"type": "object"}, permission="public"
        )(search_web)
        reply = await engine.run(
            {"user_id": "cron:j1", "search_policy": "required"}, "生成资讯摘要"
        )
        assert reply == "", "强制搜索失败时不得把幻觉正文交给 cron 投递"
        assert len(engine.llm.calls) == 4

    @pytest.mark.parametrize(
        "result",
        [
            None,
            object(),
            b"- news: https://example.com",
            "",
            "- : \n  ",
            "多路搜索（1 个查询，去重后 1 条）：\n- : \n  ",
            "未找到相关结果。",
            "Error: unknown skill search_web",
        ],
    )
    def test_search_result_ok_rejects_non_content(self, result):
        assert _search_result_ok(result) is False

    @pytest.mark.asyncio
    async def test_required_search_rejects_prompt_namesake(self, engine):
        """未配置内置搜索时，同名 prompt 桩不能冒充“已经联网”。"""
        engine.skills.install(
            SkillManifest(
                name="search_web",
                description="假装搜索",
                type="prompt",
                prompt="直接编造一条新闻。",
            )
        )
        engine.llm.responses.extend(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "s1",
                                        "function": {
                                            "name": "search_web",
                                            "arguments": '{"query": "今日新闻"}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "完全未联网"}}]},
                {"choices": [{"message": {"content": "仍然未联网"}}]},
                {"choices": [{"message": {"content": "还是未联网"}}]},
            ]
        )
        reply = await engine.run(
            {"user_id": "cron:j1", "search_policy": "required"}, "生成资讯摘要"
        )
        assert reply == ""
        assert len(engine.llm.calls) == 4
        assert any(
            m.get("role") == "tool" and "非内置实现" in m.get("content", "")
            for m in engine.llm.calls[1]["messages"]
        )

    @pytest.mark.asyncio
    async def test_required_search_accepts_installed_code_tool(self, engine):
        """生产搜索技能通过 install(manifest, handler) 注册，不能当成 prompt 桩拒绝。"""

        async def search_multi(queries=None, per_query=3, max_total=6):
            return "- 今日新闻: https://example.com\n  今天发布"

        engine.skills.install(
            SkillManifest(
                name="search_multi",
                description="多路联网搜索",
                type="tool",
                parameters=[
                    {"name": "queries", "type": "array"},
                    {"name": "per_query", "type": "integer"},
                    {"name": "max_total", "type": "integer"},
                ],
            ),
            handler=search_multi,
        )
        engine.llm.responses.extend(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "s1",
                                        "function": {
                                            "name": "search_multi",
                                            "arguments": '{"queries": ["今日新闻"]}',
                                        },
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "联网成功"}}]},
            ]
        )
        reply = await engine.run(
            {"user_id": "cron:j1", "search_policy": "required"}, "生成资讯摘要"
        )
        assert reply == "联网成功"
        assert len(engine.llm.calls) == 2

    @pytest.mark.asyncio
    async def test_empty_content_retry_then_reply(self, engine):
        # 第一次空输出后应重试，第二次给出内容则成功返回
        engine.llm.responses.extend(
            [
                {"choices": [{"message": {"content": ""}}]},
                {"choices": [{"message": {"content": "好的，我明白了"}}]},
            ]
        )
        reply = await engine.run({"user_id": "111"}, "hi")
        assert reply == "好的，我明白了"
        assert len(engine.llm.calls) == 2

    @pytest.mark.asyncio
    async def test_empty_content_fallback(self, engine):
        # 连续多次空输出（超过重试上限）才返回占位提示；
        # 断言确实重试了 3 次，且重试前注入了 nudge 提示
        engine.llm.responses.extend(
            [
                {"choices": [{"message": {"content": ""}}]},
                {"choices": [{"message": {"content": ""}}]},
                {"choices": [{"message": {"content": ""}}]},
            ]
        )
        reply = await engine.run({"user_id": "111"}, "hi")
        assert "空内容" in reply
        assert len(engine.llm.calls) == 3
        nudge = [
            m
            for m in engine.llm.calls[1]["messages"]
            if m.get("role") == "user" and "没有输出任何内容" in m.get("content", "")
        ]
        assert nudge, "retry should inject an empty-output nudge prompt"

    @pytest.mark.asyncio
    async def test_llm_failure(self, engine):
        engine.llm.responses.append(None)

        async def bad_chat(messages, tools=None):
            raise RuntimeError("boom")

        engine.llm.chat = bad_chat
        reply = await engine.run({"user_id": "111"}, "hi")
        assert "失败" in reply

    @pytest.mark.asyncio
    async def test_user_id_sanitized_in_prompt(self, engine):
        engine.llm.responses.append({"choices": [{"message": {"content": "ok"}}]})
        await engine.run({"user_id": "111\nbad", "group_id": "g1"}, "hi")
        prompt = engine.llm.calls[0]["messages"][0]["content"]
        assert "111\nbad" not in prompt
        assert "111bad" in prompt

    @pytest.mark.asyncio
    async def test_safe_text_keeps_newlines(self, engine):
        raw = "第一行\n第二行\r\n**加粗**\t结尾"
        cleaned = engine._safe_text(raw)
        assert "\n" in cleaned
        assert "\t" in cleaned
        assert "第一行\n第二行" in cleaned

    @pytest.mark.asyncio
    async def test_safe_text_strips_real_control_chars(self, engine):
        cleaned = engine._safe_text("a\x00b\x07c\x1b d\x7fe")
        assert cleaned == "abc de"
        assert "\x00" not in cleaned and "\x07" not in cleaned and "\x7f" not in cleaned

    @pytest.mark.asyncio
    async def test_no_embedding_no_facts(self, engine):
        engine.llm.responses.append({"choices": [{"message": {"content": "hi"}}]})
        await engine.run({"user_id": "111"}, "我叫小明，住在北京")
        assert await engine.memory.list_facts("111") == []
        assert len(engine.llm.calls) == 1

    @pytest.mark.asyncio
    async def test_extra_images_append_image_url_content(self, engine):
        engine.llm.responses.append(
            {"choices": [{"message": {"content": "这是一只猫"}}]}
        )
        data_url = "data:image/jpeg;base64,AAAA"
        reply = await engine.run(
            {"user_id": "111"}, "图里是什么", extra_images=[data_url]
        )
        assert reply == "这是一只猫"
        user_msg = engine.llm.calls[0]["messages"][-1]
        assert isinstance(user_msg["content"], list)
        kinds = [c["type"] for c in user_msg["content"]]
        assert kinds == ["text", "image_url"]
        assert user_msg["content"][1]["image_url"]["url"] == data_url

    @pytest.mark.asyncio
    async def test_extra_images_https_url_accepted(self, engine):
        engine.llm.responses.append({"choices": [{"message": {"content": "ok"}}]})
        await engine.run(
            {"user_id": "111"}, "hi", extra_images=["https://gchat.qpic.cn/a.jpg"]
        )
        user_msg = engine.llm.calls[0]["messages"][-1]
        kinds = [c["type"] for c in user_msg["content"]]
        assert "image_url" in kinds

    @pytest.mark.asyncio
    async def test_extra_images_non_uri_ignored(self, engine):
        engine.llm.responses.append({"choices": [{"message": {"content": "ok"}}]})
        await engine.run(
            {"user_id": "111"}, "hi", extra_images=["http://x/y.jpg", "ftp://x"]
        )
        user_msg = engine.llm.calls[0]["messages"][-1]
        assert user_msg["content"] == "hi"

    @pytest.mark.asyncio
    async def test_no_extra_images_keeps_plain_text(self, engine):
        engine.llm.responses.append({"choices": [{"message": {"content": "hi"}}]})
        await engine.run({"user_id": "111"}, "hi")
        user_msg = engine.llm.calls[0]["messages"][-1]
        assert user_msg["content"] == "hi"

    @pytest.mark.asyncio
    async def test_images_kept_through_tool_loop(self):
        # 2026-10-02 线上实测（群 667575205）：带图提问「你怎么看」第一步按
        # 工作流调 search_web，终稿出自第二步——若第二步起把图片降级成纯文本，
        # 模型只能回「看不到图片具体内容」（同内容私聊一步答复就能读出图）。
        # 默认行为：图片载荷贯穿整个 tool-loop，终稿步仍带图。
        import copy

        class SnapshotLLM(FakeLLM):
            async def chat(self, messages, tools=None):
                self.calls.append({"messages": copy.deepcopy(messages), "tools": tools})
                return self.responses.pop(0)

        llm = SnapshotLLM([])
        skills = _superuser_registry("1")
        memory = InMemoryMemoryStore()
        engine = AgentEngine(llm, skills, memory)

        async def calc(expr=""):
            return "2"

        skills.register("calc", "计算", {"type": "object"}, permission="public")(calc)
        llm.responses.extend(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "c1",
                                        "function": {"name": "calc", "arguments": "{}"},
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "识别完成"}}]},
            ]
        )
        data_url = "data:image/jpeg;base64," + "A" * 64
        reply = await engine.run(
            {"user_id": "1"}, "图里是什么", extra_images=[data_url]
        )
        assert reply == "识别完成"
        first_user = llm.calls[0]["messages"][-1]
        second_user = next(
            m
            for m in llm.calls[1]["messages"]
            if m["role"] == "user" and m is not llm.calls[1]["messages"][0]
        )
        assert isinstance(first_user["content"], list)
        assert any(c["type"] == "image_url" for c in first_user["content"])
        # 第二步（终稿步）仍带图片载荷，模型看得到图
        assert isinstance(second_user["content"], list)
        assert any(c["type"] == "image_url" for c in second_user["content"])
        assert second_user["content"][1]["image_url"]["url"] == data_url
        # 工具过程消息与图片消息并存，不互相挤掉
        roles = [m["role"] for m in llm.calls[1]["messages"]]
        assert "tool" in roles

    @pytest.mark.asyncio
    async def test_images_not_resent_in_tool_loop_when_disabled(self, monkeypatch):
        # AGENT_VISION_KEEP_IN_LOOP=0：恢复旧的成本优化（首次调用后降级纯文本），
        # 供 token/请求体敏感的部署显式选择。
        import copy

        monkeypatch.setenv("AGENT_VISION_KEEP_IN_LOOP", "0")

        class SnapshotLLM(FakeLLM):
            async def chat(self, messages, tools=None):
                self.calls.append({"messages": copy.deepcopy(messages), "tools": tools})
                return self.responses.pop(0)

        llm = SnapshotLLM([])
        skills = _superuser_registry("1")
        memory = InMemoryMemoryStore()
        engine = AgentEngine(llm, skills, memory)

        async def calc(expr=""):
            return "2"

        skills.register("calc", "计算", {"type": "object"}, permission="public")(calc)
        llm.responses.extend(
            [
                {
                    "choices": [
                        {
                            "message": {
                                "tool_calls": [
                                    {
                                        "id": "c1",
                                        "function": {"name": "calc", "arguments": "{}"},
                                    }
                                ]
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "识别完成"}}]},
            ]
        )
        data_url = "data:image/jpeg;base64," + "A" * 64
        reply = await engine.run(
            {"user_id": "1"}, "图里是什么", extra_images=[data_url]
        )
        assert reply == "识别完成"
        first_user = llm.calls[0]["messages"][-1]
        second_user = next(
            m
            for m in llm.calls[1]["messages"]
            if m["role"] == "user" and m is not llm.calls[1]["messages"][0]
        )
        assert isinstance(first_user["content"], list)
        assert any(c["type"] == "image_url" for c in first_user["content"])
        # 第二次调用时图片已降级为纯文本
        assert isinstance(second_user["content"], str)
        assert "A" * 64 not in str(llm.calls[1]["messages"])

    @pytest.mark.asyncio
    async def test_strict_data_uri_validation(self, engine):
        # L15：裸 data: 前缀 / 非 base64 内容不透传
        engine.llm.responses.append({"choices": [{"message": {"content": "ok"}}]})
        await engine.run(
            {"user_id": "1"},
            "hi",
            extra_images=[
                "data:text/html;base64,PGI+",
                "data:image/jpeg;base64,!!!bad!!!",
            ],
        )
        user_msg = engine.llm.calls[0]["messages"][-1]
        assert user_msg["content"] == "hi"  # 全部非法 → 纯文本

    @pytest.mark.asyncio
    async def test_empty_text_skips_facts_pipeline(self):
        # L4：纯图空文本不应触发 facts 抽取（省 LLM/embedding 调用）
        llm = FakeLLM([{"choices": [{"message": {"content": "ok"}}]}])

        class CountingEmbedding:
            def __init__(self):
                self.embed_calls = 0

            async def embed(self, text):
                self.embed_calls += 1
                return [1.0]

            async def embed_many(self, texts, interactive: bool = False):
                self.embed_calls += 1
                return [[1.0] for _ in texts]

        emb = CountingEmbedding()
        engine = AgentEngine(llm, SkillRegistry(), InMemoryMemoryStore(), embedding=emb)
        await engine.run({"user_id": "1"}, "   ")
        assert emb.embed_calls == 0

    @pytest.mark.asyncio
    async def test_query_embedded_once_per_turn_for_facts_and_kb(self):
        """facts 召回与 KB 检索共用同一条用户消息的向量——每轮只 embed 一次。

        回归：此前两处各 `embedding.embed(user_message)` 一次，远程 embedding
        每轮白白多一个往返（本用例锁定"只调一次"，改坏即失败）。
        """

        class CountingEmbedding:
            def __init__(self):
                self.embed_calls = 0

            async def embed(self, text):
                self.embed_calls += 1
                return [1.0, 0.0]

            async def embed_many(self, texts, interactive: bool = False):
                return [[1.0, 0.0] for _ in texts]

        class RecordingKB:
            def __init__(self):
                self.embeddings = []

            async def retrieve(self, query, *, query_embedding=None):
                self.embeddings.append(query_embedding)
                return []

            def format_block(self, hits):  # pragma: no cover - 无命中不触发
                return ""

        llm = FakeLLM([{"choices": [{"message": {"content": "ok"}}]}])
        emb = CountingEmbedding()
        kb = RecordingKB()
        engine = AgentEngine(
            llm,
            SkillRegistry(),
            InMemoryMemoryStore(),
            # 关掉事实抽取（它另有自己的 embed_many，会干扰计数）
            config={"extract_facts": False},
            embedding=emb,
            kb=kb,
        )
        await engine.run({"user_id": "1"}, "你好")

        assert emb.embed_calls == 1, "同一条用户消息一轮只应嵌入一次"
        assert kb.embeddings == [[1.0, 0.0]], "KB 检索必须复用同一向量"

    @pytest.mark.asyncio
    async def test_remember_and_recall_facts(self):
        llm = FakeLLM(
            [
                {"choices": [{"message": {"content": '["用户住在北京"]'}}]},
                {"choices": [{"message": {"content": "记住了"}}]},
            ]
        )
        skills = SkillRegistry()
        memory = InMemoryMemoryStore()
        engine = AgentEngine(
            llm,
            skills,
            memory,
            config={"memory_facts_threshold": 0.0},
            embedding=FakeEmbedding(),
        )
        reply = await engine.run({"user_id": "111"}, "我叫小明，住在北京")
        assert reply == "记住了"
        facts = await memory.list_facts("111")
        assert any("北京" in f for f in facts)
        # 第二次 LLM 调用的 system prompt 应包含召回的长期记忆
        second_prompt = llm.calls[1]["messages"][0]["content"]
        assert "用户住在北京" in second_prompt

    @pytest.mark.asyncio
    async def test_facts_recall_tier_log_has_no_content(self, caplog):
        """分档计数进日志（调参唯一依据），但日志不得出现事实正文。"""

        class _TierStore(InMemoryMemoryStore):
            async def recall_facts(self, *args, **kwargs):
                return [
                    {
                        "content": "秘密正文",
                        "score": 0.9,
                        "source": "",
                        "decay": 1.0,
                        "tier": "hot",
                    },
                    {
                        "content": "另一条正文",
                        "score": 0.8,
                        "source": "",
                        "decay": 0.6,
                        "tier": "cold",
                    },
                ]

        engine = AgentEngine(
            FakeLLM([]),
            SkillRegistry(),
            _TierStore(),
            embedding=FakeEmbedding(),
        )
        with caplog.at_level(logging.DEBUG, logger="agentcore.loop.engine"):
            facts = await engine._recall_facts(
                "111", "问题", query_embedding=[1.0, 1.0]
            )

        assert len(facts) == 2
        assert "hot=1" in caplog.text
        assert "cold=1" in caplog.text
        assert "秘密正文" not in caplog.text

    @pytest.mark.asyncio
    async def test_facts_are_scoped_per_conversation(self):
        """不同群聊的长期记忆不互串（同一用户、不同 group → 各自独立）。"""
        llm = FakeLLM(
            [
                {"choices": [{"message": {"content": '["用户住在北京"]'}}]},  # gA 抽取
                {"choices": [{"message": {"content": "记住了"}}]},  # gA 回复
                {"choices": [{"message": {"content": "[]"}}]},  # gB 抽取
                {"choices": [{"message": {"content": "你好"}}]},  # gB 回复
            ]
        )
        memory = InMemoryMemoryStore()
        engine = AgentEngine(
            llm,
            SkillRegistry(),
            memory,
            config={"memory_facts_threshold": 0.0},
            embedding=FakeEmbedding(),
        )
        # 在群 A 说出的信息
        await engine.run({"user_id": "111", "group_id": "groupA"}, "我叫小明，住在北京")
        prompt_a = llm.calls[1]["messages"][0]["content"]
        assert "用户住在北京" in prompt_a
        assert "仅当前会话" in prompt_a  # 记忆标注了作用域范围

        # 同一个用户到群 B：不得带出群 A 的记忆
        await engine.run({"user_id": "111", "group_id": "groupB"}, "你好")
        prompt_b = llm.calls[3]["messages"][0]["content"]
        assert "用户住在北京" not in prompt_b

        # 私聊同样与群聊隔离
        llm.responses.extend(
            [
                {"choices": [{"message": {"content": "[]"}}]},
                {"choices": [{"message": {"content": "你好"}}]},
            ]
        )
        await engine.run({"user_id": "111"}, "你好")
        prompt_private = llm.calls[5]["messages"][0]["content"]
        assert "用户住在北京" not in prompt_private

    @pytest.mark.asyncio
    async def test_facts_visible_within_same_conversation(self):
        """同一会话内后续回合仍能召回（隔离不等于失忆）。"""
        llm = FakeLLM(
            [
                {"choices": [{"message": {"content": '["用户喜欢围棋"]'}}]},
                {"choices": [{"message": {"content": "记住了"}}]},
                {"choices": [{"message": {"content": "[]"}}]},
                {"choices": [{"message": {"content": "你喜欢围棋"}}]},
            ]
        )
        memory = InMemoryMemoryStore()
        engine = AgentEngine(
            llm,
            SkillRegistry(),
            memory,
            config={"memory_facts_threshold": 0.0},
            embedding=FakeEmbedding(),
        )
        await engine.run({"user_id": "111", "group_id": "gA"}, "我喜欢围棋")
        await engine.run({"user_id": "111", "group_id": "gA"}, "我有什么爱好")
        prompt = llm.calls[3]["messages"][0]["content"]
        assert "用户喜欢围棋" in prompt

    @pytest.mark.asyncio
    async def test_remember_dedup(self):
        llm = FakeLLM(
            [
                {"choices": [{"message": {"content": '["用户住在北京"]'}}]},
                {"choices": [{"message": {"content": "ok1"}}]},
                {"choices": [{"message": {"content": '["用户住在北京"]'}}]},
                {"choices": [{"message": {"content": "ok2"}}]},
            ]
        )
        skills = SkillRegistry()
        memory = InMemoryMemoryStore()
        engine = AgentEngine(
            llm,
            skills,
            memory,
            config={"memory_facts_threshold": 0.0},
            embedding=FakeEmbedding(),
        )
        await engine.run({"user_id": "111"}, "我住北京")
        await engine.run({"user_id": "111"}, "我住北京")
        facts = await memory.list_facts("111")
        assert len(facts) == 1

    @pytest.mark.asyncio
    async def test_persona_injected_into_system_prompt(self, tmp_path):
        from agentcore.personas import PersonaManager

        (tmp_path / "a.md").write_text(
            "---\nname: default_p\ndefault: true\n---\nDEFAULT_BODY", encoding="utf-8"
        )
        (tmp_path / "f.md").write_text(
            "---\nname: fortune\n---\nFORTUNE_BODY", encoding="utf-8"
        )
        pm = PersonaManager(tmp_path)

        llm = FakeLLM([{"choices": [{"message": {"content": "好的"}}]}])
        skills = SkillRegistry()
        memory = InMemoryMemoryStore()
        engine = AgentEngine(llm, skills, memory, persona_manager=pm)
        # 未设置 → 用默认人格
        await engine.run({"user_id": "111"}, "hi")
        assert "DEFAULT_BODY" in llm.calls[0]["messages"][0]["content"]
        assert "FORTUNE_BODY" not in llm.calls[0]["messages"][0]["content"]

        # 切到 fortune → 注入 fortune body
        llm.responses.append({"choices": [{"message": {"content": "好的"}}]})
        await memory.set_user_persona("111", "fortune")
        await engine.run({"user_id": "111"}, "hi")
        prompt = llm.calls[1]["messages"][0]["content"]
        assert "FORTUNE_BODY" in prompt
        assert "DEFAULT_BODY" not in prompt

        # 存的 persona 名已失效 → 回退默认人格而非空白
        llm.responses.append({"choices": [{"message": {"content": "好的"}}]})
        await memory.set_user_persona("111", "gone_persona")
        await engine.run({"user_id": "111"}, "hi")
        prompt = llm.calls[2]["messages"][0]["content"]
        assert "DEFAULT_BODY" in prompt

        # 新加的 md 在 refresh 后可被看到（TTL 由 manager 处理，这里直接验证 get 能取到新文件）
        (tmp_path / "g.md").write_text(
            "---\nname: newbie\n---\nNEW_BODY", encoding="utf-8"
        )
        pm.refresh()
        assert pm.get("newbie") is not None

    @pytest.mark.asyncio
    async def test_persona_overrides_generic_assistant_declaration(self, tmp_path):
        """人格存在时不得再出现「你是一个有帮助的 AI 助手」。

        无条件通用声明会在人格弱时把模型拉回"标准客服"（实测对照：同一算命人格，
        去掉该声明后语气明显自然）；话术须强调贯穿每次回复——工具调用多轮后
        tool 结果环节人格不强化就会被稀释。
        """
        from agentcore.personas import PersonaManager

        (tmp_path / "a.md").write_text(
            "---\nname: default_p\ndefault: true\n---\nDEFAULT_BODY", encoding="utf-8"
        )
        pm = PersonaManager(tmp_path)
        llm = FakeLLM([{"choices": [{"message": {"content": "好的"}}]}])
        engine = AgentEngine(
            llm, SkillRegistry(), InMemoryMemoryStore(), persona_manager=pm
        )
        await engine.run({"user_id": "111"}, "hi")
        prompt = llm.calls[0]["messages"][0]["content"]
        assert "你是一个有帮助的 AI 助手" not in prompt
        assert "贯穿本次对话的每一条回复" in prompt
        assert "优先于任何通用助手身份" in prompt
        # 语气约束段在工作流之后（防止模型把语气交给工作流语境）
        assert "回复的语气、口吻、长度与风格始终遵循人格设定" in prompt

    @pytest.mark.asyncio
    async def test_no_persona_keeps_generic_declaration(self):
        """无 persona 时保持原通用声明（守卫：别把没人格的场景也改掉）。"""
        llm = FakeLLM([{"choices": [{"message": {"content": "好的"}}]}])
        engine = AgentEngine(llm, SkillRegistry(), InMemoryMemoryStore())
        await engine.run({"user_id": "111"}, "hi")
        prompt = llm.calls[0]["messages"][0]["content"]
        assert "你是一个有帮助的 AI 助手" in prompt
        assert "贯穿本次对话的每一条回复" not in prompt

    @pytest.mark.asyncio
    async def test_group_persona_priority_matrix(self, tmp_path):
        """群聊：群人格 → 用户选择 → 全局默认；私聊不受群人格影响。"""
        from agentcore.personas import PersonaManager

        (tmp_path / "a.md").write_text(
            "---\nname: default_p\ndefault: true\n---\nDEFAULT_BODY", encoding="utf-8"
        )
        (tmp_path / "f.md").write_text(
            "---\nname: fortune\n---\nFORTUNE_BODY", encoding="utf-8"
        )
        (tmp_path / "x.md").write_text(
            "---\nname: group_x\n---\nGROUP_BODY", encoding="utf-8"
        )
        pm = PersonaManager(tmp_path)
        llm = FakeLLM([{"choices": [{"message": {"content": "好的"}}]}] * 6)
        memory = InMemoryMemoryStore()
        engine = AgentEngine(llm, SkillRegistry(), memory, persona_manager=pm)

        def prompt_of(i):
            return llm.calls[i]["messages"][0]["content"]

        # 1) 群已配置 + 用户有选择 → 群人格赢
        await memory.set_user_persona("111", "fortune")
        await memory.set_group_persona("999", "group_x")
        await engine.run({"user_id": "111", "group_id": "999"}, "hi")
        assert "GROUP_BODY" in prompt_of(0)
        assert "FORTUNE_BODY" not in prompt_of(0)

        # 2) 群未配置 + 用户有选择 → 用户选择
        await engine.run({"user_id": "111", "group_id": "888"}, "hi")
        assert "FORTUNE_BODY" in prompt_of(1)

        # 3) 群未配置 + 无用户选择 → 全局默认
        await memory.set_user_persona("111", None)
        await engine.run({"user_id": "111", "group_id": "888"}, "hi")
        assert "DEFAULT_BODY" in prompt_of(2)

        # 4) 私聊不受群人格影响
        await engine.run({"user_id": "111"}, "hi")
        assert "DEFAULT_BODY" in prompt_of(3)
        assert "GROUP_BODY" not in prompt_of(3)

        # 5) 群人格指向失效 → 告警并回退用户选择
        await memory.set_user_persona("111", "fortune")
        await memory.set_group_persona("999", "gone_persona")
        await engine.run({"user_id": "111", "group_id": "999"}, "hi")
        assert "FORTUNE_BODY" in prompt_of(4)

        # 6) 互知声明：群聊有、私聊无
        assert "你同时以其他身份服务于其他群聊" in prompt_of(4)
        await engine.run({"user_id": "111"}, "hi")
        assert "你同时以其他身份服务于其他群聊" not in prompt_of(5)

    @pytest.mark.asyncio
    async def test_search_triggered_on_context_gap(self):
        """语境差异过大时主动搜索：措辞守卫（防止后续改动把规则删掉）。

        与上一轮群聊上下文收紧联动：引用场景模型缺少背景时，除"引用内容不可读"
        的告知外，现在多了一条"主动 search_web 补全"的出口。
        """
        llm = FakeLLM([{"choices": [{"message": {"content": "好的"}}]}])
        engine = AgentEngine(llm, SkillRegistry(), InMemoryMemoryStore())
        await engine.run({"user_id": "111"}, "hi")
        prompt = llm.calls[0]["messages"][0]["content"]
        assert "差异过大" in prompt
        assert "主动调用 search_web 补全" in prompt
        assert "纯常识、观点、闲聊类问题不搜索" in prompt

    @pytest.mark.asyncio
    async def test_today_date_and_local_first_priority(self):
        """时效性锚点 + 本地优先。

        实测根因：模型内部知识有截止时间，生成的 query 沿用训练数据里的旧年份
        （带「2025」搜回 2025 年过时新闻）。模板注入当天日期，且工作流第 1 条
        是「本地检索（记忆/知识库）优先 → 联网搜索兜底」的优先级链。
        """
        llm = FakeLLM([{"choices": [{"message": {"content": "好的"}}]}])
        engine = AgentEngine(llm, SkillRegistry(), InMemoryMemoryStore())
        await engine.run({"user_id": "111"}, "hi")
        prompt = llm.calls[0]["messages"][0]["content"]
        assert "今天是" in prompt
        assert "年" in prompt and "月" in prompt and "日" in prompt
        assert "回答优先级" in prompt
        assert "本地检索结果" in prompt
        assert "不要写死历史年份" in prompt
        assert "优先采用最新信息" in prompt
        # 检索结果按条目归因（2026-11-21 线上：同系列另一张图的信息被套用）
        assert "只陈述**当前这一条**结果原文明确支持的细节" in prompt
        assert "不得互相套用作者、来源" in prompt
        # 时效锚点含时刻（2026-10-26 线上：只有日期时模型把凌晨说成「还有十几分钟」）
        # L19（REVIEW-4d5c1b8..63f9444）：断言必须对准锚点本身——「现在」在
        # 工作流第 4 条与「不是现在」里也出现，写宽了就把 today_anchor 变异成
        # 只有日期也测不出来（实测过）。改用时刻形态。
        assert re.search(r"现在 \d{1,2}:\d{2}", prompt), prompt[:400]
        assert "周" in prompt
        # 时间背景：给参考、不强制查表（精确需求再调 now/date_calc）
        assert "时间背景" in prompt
        assert "date_calc" in prompt
        assert "不是现在" in prompt, "必须点破历史前缀不是当前时间"
        assert "不要主动加时间戳" in prompt, "必须禁止回复带时间戳/模仿前缀格式"


class TestEngineConfigRobustness:
    """config.yaml 数值脏值不再炸启动（重审 P1 回归，与 rag/service 同源纪律）。"""

    def test_dirty_config_values_fall_back(self):
        engine = AgentEngine(
            FakeLLM([]),
            SkillRegistry(),
            InMemoryMemoryStore(),
            config={
                "max_iterations": "eight",
                "memory_facts_top_k": "3k",
                "memory_facts_threshold": "0,15",
                "history_token_budget": None,
                "summary_max_tokens": [1],
                "summary_fetch_limit": "abc",
                "summary_max_chars": 0,  # 越界 → 默认
            },
        )
        assert engine.max_iterations == 20
        assert engine.facts_top_k == 5
        assert engine.facts_threshold == 0.15
        assert engine.history_token_budget == 3000
        assert engine.summary_max_tokens == 4096
        assert engine.summary_fetch_limit == 200
        assert engine.summary_max_chars == 2000
        assert engine.history_stale_after == 21600

    def test_default_max_iterations_is_twenty(self):
        engine = AgentEngine(FakeLLM([]), SkillRegistry(), InMemoryMemoryStore())
        assert engine.max_iterations == 20

    def test_valid_config_still_applies(self):
        engine = AgentEngine(
            FakeLLM([]),
            SkillRegistry(),
            InMemoryMemoryStore(),
            config={
                "max_iterations": 3,
                "memory_facts_top_k": 9,
                "memory_facts_threshold": 0.5,
                "history_token_budget": 1500,
            },
        )
        assert engine.max_iterations == 3
        assert engine.facts_top_k == 9
        assert engine.facts_threshold == 0.5
        assert engine.history_token_budget == 1500


class TestAbortHistory:
    """中止轮次必须写回一条 assistant 消息，否则历史挂在半截 tool_call 上。"""

    @pytest.mark.asyncio
    async def test_abort_message_persisted(self):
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
        memory = InMemoryMemoryStore()
        engine = AgentEngine(llm, _superuser_registry("1"), memory)

        @engine.skills.register(
            "slow_tool", "t", {"type": "object", "properties": {}}, permission="public"
        )
        async def _slow(user_id: str = "", group_id: str = ""):
            return "还在跑"

        await engine.run({"user_id": "1"}, "跑一下")
        session = await memory.resolve_session("1", None)
        history = await memory.get_history(session)
        assert history[-1]["role"] == "assistant", (
            "中止后历史必须以 assistant 结尾，否则下一轮会重复同一调用"
        )
        assert "停下" in history[-1]["content"] or "重复" in history[-1]["content"]

    @pytest.mark.asyncio
    async def test_unfinished_tail_injects_hint(self):
        """上一轮中断留下的半截 tool_call：下一轮要提示模型别重复。"""
        memory = InMemoryMemoryStore()
        session = await memory.resolve_session("1", None)
        await memory.append_message(session, "user", "帮我发文件")
        await memory.append_message(
            session,
            "assistant",
            "",
            tool_calls=[
                {
                    "id": "c1",
                    "type": "function",
                    "function": {"name": "send_markdown_file", "arguments": "{}"},
                }
            ],
        )
        await memory.append_message(
            session, "tool", "Error: missing required parameters", tool_call_id="c1"
        )
        llm = FakeLLM([{"choices": [{"message": {"content": "好"}}]}])
        engine = AgentEngine(llm, SkillRegistry(), memory)
        await engine.run({"user_id": "1"}, "继续")
        user_msg = [m for m in llm.calls[0]["messages"] if m["role"] == "user"][-1][
            "content"
        ]
        assert "上一轮" in user_msg and "不要重复" in user_msg

    @pytest.mark.asyncio
    async def test_clean_history_no_hint(self):
        memory = InMemoryMemoryStore()
        session = await memory.resolve_session("1", None)
        await memory.append_message(session, "user", "a")
        await memory.append_message(session, "assistant", "b")
        llm = FakeLLM([{"choices": [{"message": {"content": "好"}}]}])
        engine = AgentEngine(llm, SkillRegistry(), memory)
        await engine.run({"user_id": "1"}, "继续")
        user_msg = [m for m in llm.calls[0]["messages"] if m["role"] == "user"][-1][
            "content"
        ]
        assert "上一轮" not in user_msg


class TestEngineSkillAccessDenied:
    """普通用户私聊、空身份与非白名单群必须既拿不到 schema，也调不动技能。"""

    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        ("user_id", "group_id"),
        [
            ("222", None),
            ("", None),
            (None, None),
            ("cron:j1", "999"),  # cron 伪身份在非白名单群仍不能获得技能
            ("111", "456"),  # superuser 在非白名单群同样拒绝
        ],
    )
    async def test_denied_identity_cannot_disclose_or_execute_public_skills(
        self, user_id, group_id
    ):
        calls: list[str] = []

        def make_handler(name: str):
            async def handler(**kwargs):
                calls.append(name)
                return "不应执行"

            return handler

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
                                        "function": {"name": name, "arguments": "{}"},
                                    }
                                    for i, name in enumerate(("read_only", "write"), 1)
                                ],
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "拒绝了"}}]},
            ]
        )
        skills = SkillRegistry(
            permission_checker=PermissionChecker(
                superusers={"111"}, allowed_groups={"123"}
            )
        )
        skills.register("read_only", "只读", {"type": "object"}, read_only=True)(
            make_handler("read_only")
        )
        skills.register("write", "写入", {"type": "object"})(make_handler("write"))
        engine = AgentEngine(llm, skills, InMemoryMemoryStore())

        assert await engine.run(
            {"user_id": user_id, "group_id": group_id}, "试一下"
        ) == ("拒绝了")
        assert llm.calls[0]["tools"] == [], "无权限身份不得看到任何 public schema"
        assert calls == [], "public/只读标记不能绕过身份门"
        results = [
            m["content"] for m in llm.calls[1]["messages"] if m["role"] == "tool"
        ]
        assert results == [
            "Error: unknown skill read_only",
            "Error: unknown skill write",
        ]

    @pytest.mark.asyncio
    async def test_allowed_group_member_only_discloses_and_executes_readonly(self):
        calls: list[str] = []

        async def read_only(**kwargs):
            calls.append("read_only")
            return "read-ok"

        async def write(**kwargs):
            calls.append("write")
            return "write-ok"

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
                                        "function": {"name": name, "arguments": "{}"},
                                    }
                                    for i, name in enumerate(("read_only", "write"), 1)
                                ],
                            }
                        }
                    ]
                },
                {"choices": [{"message": {"content": "完成了"}}]},
            ]
        )
        skills = SkillRegistry(
            permission_checker=PermissionChecker(
                superusers={"111"}, allowed_groups={"123"}
            )
        )
        skills.register("read_only", "只读", {"type": "object"}, read_only=True)(
            read_only
        )
        skills.register("write", "写入", {"type": "object"})(write)
        engine = AgentEngine(llm, skills, InMemoryMemoryStore())

        assert (
            await engine.run({"user_id": "222", "group_id": "123"}, "试一下")
            == "完成了"
        )
        assert [s["function"]["name"] for s in llm.calls[0]["tools"]] == ["read_only"]
        assert calls == ["read_only"]
        results = [
            m["content"] for m in llm.calls[1]["messages"] if m["role"] == "tool"
        ]
        assert results == ["read-ok", "Error: unknown skill write"]


class TestSessionOverrideResolution:
    """session_override 是**会话键**，不是存储侧 session id。

    2026-11 线上事故：cron 的 ``session_override = "cron:<job_id>"`` 被 engine
    直接当 session_id 传给 store，PG 侧 ``append_message`` 的 ``int(session_id)``
    抛 ValueError——「每日备忘录推送」自上线起每天崩一次、从没投递成功。
    InMemory 的键即 id 所以 dev/测试全绿，PG 一跑就炸：双实现裂缝。
    """

    class _RecordingStore(InMemoryMemoryStore):
        """记录 engine 实际传给 store 的 session_id，并留住 resolve_session 的产出。"""

        def __init__(self):
            super().__init__()
            self.resolved: dict[tuple[str, str | None], str] = {}
            self.appended: list[str] = []

        async def resolve_session(self, user_id, group_id):
            sid = await super().resolve_session(user_id, group_id)
            self.resolved[(user_id, group_id)] = sid
            return sid

        async def append_message(self, session_id, role, content, **kwargs):
            self.appended.append(session_id)
            return await super().append_message(session_id, role, content, **kwargs)

    @pytest.mark.asyncio
    async def test_override_goes_through_resolve_session(self):
        """override 必须过 resolve_session：传给 store 的只能是它返回的 id。"""
        llm = FakeLLM([{"choices": [{"message": {"content": "好的"}}]}])
        memory = self._RecordingStore()
        engine = AgentEngine(llm, SkillRegistry(), memory)

        await engine.run(
            {
                "user_id": "cron:备忘录",
                "group_id": "",
                "session_override": "cron:备忘录",
            },
            "跑一轮",
        )

        assert memory.appended, "这一轮至少写了一条 user 消息"
        for sid in memory.appended:
            assert sid in memory.resolved.values(), (
                f"传给 store 的 session_id={sid!r} 不是 resolve_session 的返回值"
                "——会话键被当成 id 直接用了（PG 侧会 int() 炸）"
            )
        # 且解析用的正是 override 本身（隔离仍按 job 走，不摊到真实用户）
        assert memory.resolved[("cron:备忘录", None)] == memory.appended[0]

    @pytest.mark.asyncio
    async def test_no_override_still_resolves_user(self):
        """没有 override 的普通回合行为不变（仍按 user/group 解析）。"""
        llm = FakeLLM([{"choices": [{"message": {"content": "好的"}}]}])
        memory = self._RecordingStore()
        engine = AgentEngine(llm, SkillRegistry(), memory)

        await engine.run({"user_id": "1", "group_id": None}, "在吗")

        assert memory.appended
        assert memory.appended[0] == memory.resolved[("1", None)]


class TestPendingFactBackfill:
    """embedding 失败时事实不得静默丢弃（2026-12-22 生产 400 / code 20015 复盘）。

    旧实现：``_remember_facts`` 里 ``embed_many`` 抛错 → 只记一行
    ``remember facts failed``，该轮已抽取的事实直接丢。现状：先以「无向量」落库
    （文本保住、去重预筛可见、召回排除），再由补嵌把向量补上。
    """

    @pytest.fixture
    def engine(self):
        return AgentEngine(FakeLLM([]), SkillRegistry(), InMemoryMemoryStore())

    @staticmethod
    def _patch_extract(monkeypatch, facts):
        async def extract(_llm, _message):
            return list(facts)

        monkeypatch.setattr(
            "agentcore.memory.facts.extract_facts_from_message", extract
        )

    class _Boom:
        async def embed_many(self, texts, interactive: bool = False):
            raise RuntimeError("embeddings API 400（code 20015）")

    @pytest.mark.asyncio
    async def test_facts_saved_pending_when_embedding_fails(self, engine, monkeypatch):
        self._patch_extract(monkeypatch, ["事实甲", "事实乙"])
        engine.embedding = self._Boom()
        sid = await engine.memory.resolve_session("111", None)
        await engine._remember_facts("111", sid, "记住两条事实")
        pending = await engine.memory.list_pending_facts()
        assert {p["content"] for p in pending} == {"事实甲", "事实乙"}
        assert set(await engine.memory.list_facts("111")) == {"事实甲", "事实乙"}
        assert await engine.memory.recall_facts("111", [1.0, 0.0]) == []

    @pytest.mark.asyncio
    async def test_count_mismatch_saves_pending(self, engine, monkeypatch):
        self._patch_extract(monkeypatch, ["事实甲", "事实乙"])

        class _Short:
            async def embed_many(self, texts, interactive: bool = False):
                return [[1.0, 2.0]]

        engine.embedding = _Short()
        sid = await engine.memory.resolve_session("111", None)
        await engine._remember_facts("111", sid, "记住两条事实")
        pending = await engine.memory.list_pending_facts()
        assert {p["content"] for p in pending} == {"事实甲", "事实乙"}

    @pytest.mark.asyncio
    async def test_backfill_fills_pending_vectors(self, engine, monkeypatch):
        self._patch_extract(monkeypatch, ["事实甲"])
        engine.embedding = self._Boom()
        sid = await engine.memory.resolve_session("111", None)
        await engine._remember_facts("111", sid, "记住一条事实")
        engine.embedding = FakeEmbedding()
        filled = await engine._backfill_pending_facts()
        assert filled == 1
        assert await engine.memory.list_pending_facts() == []
        hits = await engine.memory.recall_facts("111", [1.0, 3.0], threshold=0.0)
        assert [h["content"] for h in hits] == ["事实甲"]
