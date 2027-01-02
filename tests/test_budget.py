"""M7 成本预算：按日累计、持久化、软/硬闸门、LLM/embedding 用量上报、蒸馏闸门。"""

import json
import logging
import multiprocessing
from datetime import date

import httpx
import pytest

import agentcore.budget as budget_mod
import agentcore.tz as tz_mod
from agentcore import boolenv
from agentcore.budget import CostBudget
from agentcore.embedding.client import EmbeddingClient
from agentcore.llm.client import LLMClient
from agentcore.memory.store import InMemoryMemoryStore
from agentcore.rag.service import KnowledgeBase


def _budget_writer(root, barrier, records):
    budget = CostBudget(root=root)
    budget.today()  # 先缓存旧快照，复现多进程各持一份 _days 的竞争前提
    barrier.wait(timeout=15)
    for _ in range(records):
        budget.record("chat", prompt_tokens=2, completion_tokens=3)


class TestPlatformFallback:
    def test_import_and_record_without_fcntl(self, tmp_path, monkeypatch, caplog):
        import builtins
        import importlib.util

        real_import = builtins.__import__

        def without_fcntl(name, *args, **kwargs):
            if name == "fcntl":
                raise ImportError("simulated Windows without fcntl")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", without_fcntl)
        spec = importlib.util.spec_from_file_location(
            "budget_without_fcntl", budget_mod.__file__
        )
        module = importlib.util.module_from_spec(spec)
        with caplog.at_level(logging.WARNING, logger="budget_without_fcntl"):
            spec.loader.exec_module(module)
            assert module._fcntl is None
            budget = module.CostBudget(root=tmp_path)
            budget.record("chat", prompt_tokens=3, completion_tokens=2)
            budget.record("chat", prompt_tokens=1)
        assert budget.today()["total"] == 6
        assert caplog.text.count("process-local lock") == 1


class TestCostBudgetLogic:
    def test_record_accumulates_and_persists(self, tmp_path):
        b1 = CostBudget(root=tmp_path)
        b1.record("chat", prompt_tokens=30, completion_tokens=20)
        b1.record("chat", prompt_tokens=10, completion_tokens=5)
        b1.record("embedding", prompt_tokens=99)
        day = b1.today()
        assert day["prompt"] == 40 and day["completion"] == 25
        assert day["embedding_tokens"] == 99 and day["chat_requests"] == 2
        # 新实例读同一目录：重启不丢
        b2 = CostBudget(root=tmp_path)
        assert b2.today()["total"] == 65

    def test_unchanged_file_reuses_loaded_snapshot(self, tmp_path, monkeypatch):
        """签名未变时不再读盘；其它进程写入后 inode/mtime/size 变化必须重载。"""
        from pathlib import Path

        b = CostBudget(root=tmp_path)
        b.record("chat", prompt_tokens=5, completion_tokens=5)
        path = next(tmp_path.glob("usage-*.json"))
        reads = 0
        orig_read_text = Path.read_text

        def counted(self, *args, **kwargs):
            nonlocal reads
            if self == path:
                reads += 1
            return orig_read_text(self, *args, **kwargs)

        monkeypatch.setattr(Path, "read_text", counted)
        assert b.today()["total"] == 10
        assert reads == 1
        assert b.today()["total"] == 10
        assert reads == 1, "文件签名未变时不应重复读盘"

        other = CostBudget(root=tmp_path)
        other.record("chat", prompt_tokens=2, completion_tokens=3)
        reads = 0  # other 自己的读盘不计入 b 的缓存行为
        assert b.today()["total"] == 15, "其它进程写入后必须重载，不能丢用量"
        assert reads == 1

    def test_multiple_processes_do_not_lose_usage(self, tmp_path):
        ctx = multiprocessing.get_context("fork")
        workers = 4
        records = 20
        barrier = ctx.Barrier(workers + 1)
        processes = [
            ctx.Process(target=_budget_writer, args=(tmp_path, barrier, records))
            for _ in range(workers)
        ]
        try:
            for process in processes:
                process.start()
            barrier.wait(timeout=15)
            for process in processes:
                process.join(timeout=30)
            assert all(process.exitcode == 0 for process in processes)
        finally:
            for process in processes:
                if process.is_alive():
                    process.terminate()
                    process.join(timeout=5)
        day = CostBudget(root=tmp_path).today()
        assert day["chat_requests"] == workers * records
        assert day["prompt"] == workers * records * 2
        assert day["completion"] == workers * records * 3

    def test_soft_vs_hard_gate(self, tmp_path):
        soft = CostBudget(root=tmp_path / "s", daily_tokens=100, enforce=False)
        soft.record("chat", prompt_tokens=60, completion_tokens=50)
        assert soft.chat_blocked() == (False, "")

        hard = CostBudget(root=tmp_path / "h", daily_tokens=100, enforce=True)
        hard.record("chat", prompt_tokens=60, completion_tokens=39)  # 99 < 100
        assert hard.chat_blocked() == (False, "")
        hard.record("chat", prompt_tokens=2)  # 101 >= 100
        blocked, reason = hard.chat_blocked()
        assert blocked is True and "预算" in reason

    def test_chat_reservations_are_atomic_and_releasable(self, tmp_path):
        """M6：在途预占必须计入硬闸，释放后额度才能再次使用。"""
        b = CostBudget(root=tmp_path, daily_tokens=100, enforce=True)

        ok, first = b.reserve_chat()
        assert ok and first is not None
        assert b.chat_blocked()[0] is True, "在途预占应让并发调用看到预算已占满"
        assert b.reserve_chat() == (False, None)

        b.release_chat(first)
        assert b.chat_blocked() == (False, "")
        ok, second = b.reserve_chat()
        assert ok and second is not None
        b.record("chat", prompt_tokens=60)
        b.release_chat(second)
        ok, third = b.reserve_chat()
        assert ok and third is not None, "结算后按真实剩余额度重新预占"
        b.release_chat(third)

    def test_no_budget_never_blocks_without_writing_disk(self, tmp_path):
        b = CostBudget(root=tmp_path, daily_tokens=0, enforce=True)
        assert b.chat_blocked() == (False, "")
        assert not list(tmp_path.glob("usage-*.json")), "闸门早退不得产生任何落盘"

    def test_record_month_boundary_uses_single_now(self, tmp_path, monkeypatch):
        """M4 回归（REVIEW-fad144b..bbd8913）：_day 与 _save 必须同源取时，
        跨月午夜不能把 9 月的账写进 10 月文件。"""
        pending = [date(2026, 9, 30), date(2026, 10, 1)]

        # 取时入口已统一到 agentcore.tz（预算日界与 push 日键/正文「今天」同源）
        monkeypatch.setattr(
            tz_mod,
            "today_date",
            lambda: pending.pop(0) if pending else date(2026, 10, 1),
        )
        b = CostBudget(root=tmp_path)
        b.record("chat", prompt_tokens=5)
        assert (tmp_path / "usage-2026-09.json").exists()
        assert not (tmp_path / "usage-2026-10.json").exists()
        data = json.loads((tmp_path / "usage-2026-09.json").read_text(encoding="utf-8"))
        assert data["days"]["2026-09-30"]["prompt"] == 5

    def test_estimate_cost(self, tmp_path):
        b = CostBudget(
            root=tmp_path, price_prompt_per_m=1.0, price_completion_per_m=3.0
        )
        b.record("chat", prompt_tokens=1_000_000, completion_tokens=1)
        assert abs(b.estimate_cost() - (1.0 + 3.0 / 1e6)) < 1e-9
        assert CostBudget(root=tmp_path).estimate_cost() is None


class TestUsageHooks:
    @pytest.mark.asyncio
    async def test_llm_chat_records_usage(self, tmp_path, monkeypatch):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"role": "assistant", "content": "hi"}}],
                    "usage": {
                        "prompt_tokens": 11,
                        "completion_tokens": 7,
                        "total_tokens": 18,
                    },
                },
            )

        client = LLMClient()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(budget_mod, "_default", CostBudget(root=tmp_path))
        await client.chat([{"role": "user", "content": "hi"}])
        day = budget_mod._default.today()
        assert (
            day["prompt"] == 11 and day["completion"] == 7 and day["chat_requests"] == 1
        )

    @pytest.mark.asyncio
    async def test_openai_cache_usage_is_recorded(self, tmp_path, monkeypatch):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"role": "assistant", "content": "hi"}}],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 7,
                        "prompt_tokens_details": {"cached_tokens": 60},
                    },
                },
            )

        client = LLMClient()
        client._client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        monkeypatch.setattr(budget_mod, "_default", CostBudget(root=tmp_path))
        await client.chat([{"role": "user", "content": "hi"}])
        day = budget_mod._default.today()
        assert day["prompt"] == 100, "缓存统计不得改变原有输入 token 口径"
        assert day["cache_read_tokens"] == 60
        assert day["cache_write_tokens"] == 0
        assert day["cache_input_tokens"] == 100
        assert day["cache_reported_requests"] == 1

    @pytest.mark.asyncio
    async def test_anthropic_cache_usage_survives_normalization(
        self, tmp_path, monkeypatch
    ):
        from agentcore.llm.protocols import get_protocol

        parsed = get_protocol("anthropic").parse(
            {
                "content": [{"type": "text", "text": "ok"}],
                "usage": {
                    "input_tokens": 40,
                    "output_tokens": 5,
                    "cache_read_input_tokens": 60,
                    "cache_creation_input_tokens": 10,
                },
            }
        )
        monkeypatch.setattr(budget_mod, "_default", CostBudget(root=tmp_path))
        budget_mod.record_chat_usage(parsed["usage"], model="claude")
        day = budget_mod._default.today()
        assert day["prompt"] == 40
        assert day["cache_read_tokens"] == 60
        assert day["cache_write_tokens"] == 10
        assert day["cache_input_tokens"] == 110
        assert day["cache_reported_requests"] == 1

    def test_cache_stats_persist_and_old_ledger_defaults_to_unknown(self, tmp_path):
        b = CostBudget(root=tmp_path)
        b.record(
            "chat",
            prompt_tokens=100,
            cache_read_tokens=60,
            cache_write_tokens=10,
            cache_input_tokens=110,
        )
        assert CostBudget(root=tmp_path).today()["cache_read_tokens"] == 60
        assert b.total()["cache_input_tokens"] == 110

        old = CostBudget(root=tmp_path / "old")
        old.record("chat", prompt_tokens=100)
        assert old.today()["cache_reported_requests"] == 0

    def test_anthropic_write_only_cache_is_reported(self, tmp_path, monkeypatch):
        """L1：Anthropic 只给 cache_creation_input_tokens（无读键）时，旧实现
        reported=False 把缓存写与「已上报」计数整体丢弃。"""
        monkeypatch.setattr(budget_mod, "_default", CostBudget(root=tmp_path))
        budget_mod.record_chat_usage(
            {
                "input_tokens": 40,
                "output_tokens": 5,
                "cache_creation_input_tokens": 10,
            },
            model="claude",
        )
        day = budget_mod._default.today()
        assert day["prompt"] == 40, "缓存统计不得改变原有输入 token 口径"
        assert day["cache_read_tokens"] == 0
        assert day["cache_write_tokens"] == 10
        assert day["cache_input_tokens"] == 50
        assert day["cache_reported_requests"] == 1

    def test_openai_null_cached_tokens_is_not_reported(self, tmp_path, monkeypatch):
        """L1：prompt_tokens_details.cached_tokens 为 None 时不算已上报——
        旧实现因「键存在」把这次请求记成已上报 0% 命中。"""
        monkeypatch.setattr(budget_mod, "_default", CostBudget(root=tmp_path))
        budget_mod.record_chat_usage(
            {
                "prompt_tokens": 100,
                "completion_tokens": 5,
                "prompt_tokens_details": {"cached_tokens": None},
            },
            model="gpt",
        )
        day = budget_mod._default.today()
        assert day["prompt"] == 100
        assert day["cache_reported_requests"] == 0
        assert day["cache_input_tokens"] == 0

    def test_legacy_ledger_json_without_cache_keys_reads_clean(self, tmp_path):
        """L1：真正的旧账本 JSON 完全没有 cache_* 键（不是先 record() 写新格式）
        ——today()/total() 必须按 0/未上报兜底，不抛 KeyError、不把缺失当已上报。"""
        legacy_day = {
            "prompt": 100,
            "completion": 50,
            "embedding_tokens": 10,
            "chat_requests": 4,
            "embedding_requests": 2,
        }
        (tmp_path).mkdir(exist_ok=True)
        (tmp_path / "usage-2026-08.json").write_text(
            json.dumps({"days": {"2026-08-01": legacy_day}}), encoding="utf-8"
        )
        b = CostBudget(root=tmp_path)
        totals = b.total()
        assert totals["prompt"] == 100
        assert totals["cache_read_tokens"] == 0
        assert totals["cache_write_tokens"] == 0
        assert totals["cache_input_tokens"] == 0
        assert totals["cache_reported_requests"] == 0
        today = b.today()
        assert today["cache_input_tokens"] == 0
        assert today["cache_reported_requests"] == 0

    @pytest.mark.asyncio
    async def test_embedding_records_usage(self, tmp_path, monkeypatch):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(
                200,
                json={
                    "data": [{"index": 0, "embedding": [1.0, 2.0]}],
                    "usage": {"total_tokens": 42},
                },
            )

        real = httpx.AsyncClient

        def factory(*args, **kwargs):
            return real(*args, transport=httpx.MockTransport(handler), **kwargs)

        monkeypatch.setattr("agentcore.embedding.client.httpx.AsyncClient", factory)
        monkeypatch.setattr(budget_mod, "_default", CostBudget(root=tmp_path))
        await EmbeddingClient(base_url="https://api.test", api_key="k")._remote_embed(
            ["x"]
        )
        day = budget_mod._default.today()
        assert day["embedding_tokens"] == 42
        assert day["total"] == 0, "embedding 用量不计入对话预算"


class TestDigestBudgetGate:
    @pytest.mark.asyncio
    async def test_digest_skips_when_over_budget(self, tmp_path, monkeypatch):
        class _Emb:
            async def embed_many(self, texts, interactive: bool = False):
                return [[0.0] for _ in texts]

        class _LLM:
            calls = 0

            async def chat(self, messages, tools=None, max_tokens=None):
                _LLM.calls += 1
                return {"choices": [{"message": {"content": "[]"}}]}

        monkeypatch.setattr(
            budget_mod,
            "_default",
            CostBudget(root=tmp_path, daily_tokens=10, enforce=True),
        )
        budget_mod._default.record("chat", prompt_tokens=10)
        kb = KnowledgeBase(InMemoryMemoryStore(), _Emb(), {"min_chars": 10}, llm=_LLM())
        result = await kb.digest()
        assert result == {"status": "skipped", "reason": "daily budget exceeded"}
        assert _LLM.calls == 0


class TestEnvRobustness:
    """REVIEW-bbd8913..f6dffcc.md 的 M2：脏值/负值必须告警后回退，不能静默 fail-open。"""

    def test_dirty_value_warns_and_falls_back(self, monkeypatch, caplog):
        from agentcore.budget import _env_int

        for bad in ("1,000,000", "1e6", "十万", "abc"):
            caplog.clear()
            monkeypatch.setenv("AGENT_BUDGET_DAILY_TOKENS", bad)
            assert _env_int("AGENT_BUDGET_DAILY_TOKENS", 0) == 0
            assert "falling back" in caplog.text, bad

    def test_negative_falls_back(self, monkeypatch, caplog):
        from agentcore.budget import _env_int

        monkeypatch.setenv("AGENT_BUDGET_DAILY_TOKENS", "-5")
        assert _env_int("AGENT_BUDGET_DAILY_TOKENS", 0) == 0
        assert "negative" in caplog.text

    def test_valid_value_is_kept(self, monkeypatch):
        from agentcore.budget import _env_int

        monkeypatch.setenv("AGENT_BUDGET_DAILY_TOKENS", "1000000")
        assert _env_int("AGENT_BUDGET_DAILY_TOKENS", 0) == 1000000

    def test_configured_but_dirty_still_disables_gate_visibly(
        self, monkeypatch, caplog
    ):
        """回归语义：脏值回退后闸门确实关闭，但**必须留下告警**（此前是静默）。"""
        monkeypatch.setenv("AGENT_BUDGET_DAILY_TOKENS", "1,000,000")
        monkeypatch.setenv("AGENT_BUDGET_ENFORCE", "1")
        b = CostBudget(root="/tmp/never-used")
        assert b.daily_tokens == 0
        assert b.chat_blocked() == (False, "")
        assert "falling back" in caplog.text

    def test_enforce_dirty_value_warns_and_falls_back_to_default(
        self, monkeypatch, caplog
    ):
        """G（REVIEW 2026-11-02）：AGENT_BUDGET_ENFORCE 的脏值不得静默按「关」。

        旧实现自己复制了一份真值集 ``_TRUE``（与 boolenv 会漂移），脏值静默按
        关 = 预算没强制且无痕。
        """
        boolenv._warned.clear()
        monkeypatch.setenv("AGENT_BUDGET_ENFORCE", "disabled")
        with caplog.at_level(logging.WARNING, logger="agentcore.boolenv"):
            b = CostBudget(root="/tmp/never-used")
        assert b.enforce is False
        assert "不是布尔值" in caplog.text and "disabled" in caplog.text


class TestCorruptLedger:
    """REVIEW-bbd8913..f6dffcc.md 的 M4：结构异常的账本不得让闸门抛错（fail-open）。"""

    @pytest.mark.parametrize(
        "template",
        [
            '{"days": null}',
            '{"days": []}',
            '{"days": "x"}',
            '{"days": {"__KEY__": 5}}',
            '{"days": {"__KEY__": {"prompt": 1}}}',
            "not-json-at-all",
        ],
    )
    def test_corrupt_structures_do_not_raise(self, tmp_path, template):
        d = tmp_path / "b"
        d.mkdir()
        # 账本文件名/日键与生产同源取「今天」（agentcore.tz，默认 Asia/Shanghai）
        today = tz_mod.today_date()
        (d / f"usage-{today.strftime('%Y-%m')}.json").write_text(
            template.replace("__KEY__", today.isoformat()), encoding="utf-8"
        )
        b = CostBudget(root=d, daily_tokens=10, enforce=True)
        blocked, reason = b.chat_blocked()  # 不得抛 AttributeError/KeyError/TypeError
        assert blocked is False and reason == ""
        b.record("chat", prompt_tokens=3)  # 不得抛
        assert b.today()["total"] >= 3

    def test_non_dict_day_entry_is_ignored(self, tmp_path):
        d = tmp_path / "b2"
        d.mkdir()
        # 「今天」必须与生产同源（tz.today_date，默认 Asia/Shanghai）：裸
        # date.today() 在 UTC runner 的北京 0-8 点（=UTC 16-24 点）窗口比生产
        # 晚一天，账本写错日键——CI f782812 本用例实红（TZ=Pacific/Midway 可稳定复现）
        today = tz_mod.today_date()
        (d / f"usage-{today.strftime('%Y-%m')}.json").write_text(
            '{"days": {"'
            + today.isoformat()
            + '": 5, "1999-01-01": {"prompt": 1, "completion": 1}}}',
            encoding="utf-8",
        )
        b = CostBudget(root=d, daily_tokens=10, enforce=True)
        b.today()  # 触发加载
        assert b._days.get("1999-01-01") == {
            "prompt": 1,
            "completion": 1,
        }  # 合法条目保留
        assert b._days[today.isoformat()]["prompt"] == 0  # 非法条目(=5)被丢弃
        b.record("chat", prompt_tokens=2)
        assert b.today()["prompt"] == 2


class TestDisplayAndPriceHardening:
    """REVIEW-bbd8913..f6dffcc.md 的 L11/L12。"""

    def test_block_reason_has_no_internal_numbers(self, tmp_path):
        """L12：阻断文案直接发给普通用户，不应泄漏内部 token 用量/预算。"""
        b = CostBudget(root=tmp_path, daily_tokens=10, enforce=True)
        b.record("chat", prompt_tokens=20)
        blocked, reason = b.chat_blocked()
        assert blocked is True
        assert "20" not in reason and "10" not in reason
        assert "预算" in reason

    def test_nan_inf_negative_price_ignored(self, monkeypatch, caplog):
        """L11：nan/inf/负数单价不得进入成本估算（否则 /status 显示 ≈ nan 元）。"""
        from agentcore.budget import _env_float

        for bad in ("nan", "inf", "-1", "abc"):
            caplog.clear()
            monkeypatch.setenv("AGENT_PRICE_PROMPT_PER_M", bad)
            assert _env_float("AGENT_PRICE_PROMPT_PER_M") is None
            assert "ignored" in caplog.text

    def test_valid_price_kept(self, monkeypatch):
        from agentcore.budget import _env_float

        monkeypatch.setenv("AGENT_PRICE_PROMPT_PER_M", "2.5")
        assert _env_float("AGENT_PRICE_PROMPT_PER_M") == 2.5


class TestLedgerFilePerms:
    """M2（REVIEW-de09478..workdir）：账本文件创建即 0600。

    账本带按路由明细（``private:<QQ号>``），旧实现连 chmod 都没有，
    umask 022 下整个 data/budget 目录全局可读。
    """

    def test_month_ledger_created_0600(self, tmp_path, monkeypatch):
        import os as _os

        def _tripwire(*a, **kw):
            raise AssertionError("不得依赖 chmod 事后修补权限位")

        monkeypatch.setattr(_os, "chmod", _tripwire)
        old_umask = _os.umask(0o022)
        try:
            b = CostBudget(root=tmp_path)
            b.record("chat", 10, 5, model="m", route="private:123")
            ledger = next(tmp_path.glob("usage-*.json"))
        finally:
            _os.umask(old_umask)
        assert ledger.exists()
        assert _os.stat(ledger).st_mode & 0o777 == 0o600
        assert b.today()["total"] == 15, "权限收敛不得影响账本读写"


class TestBudgetBreakdown:
    """明细维度：by_model / by_route / total 历史累计（/usage 命令的数据源）。"""

    def test_record_breakdown_by_model_and_route(self, tmp_path):
        b = CostBudget(root=tmp_path)
        b.record("chat", 30, 20, model="step-3.7-flash", route="group:123")
        b.record("chat", 10, 5, model="step-3.7-flash", route="private:456")
        b.record("chat", 7, 3, model="fallback-model", route="group:123")
        b.record("embedding", 99, model="bge-m3", route="group:123")
        day = b.today()
        assert day["by_model"]["step-3.7-flash"]["requests"] == 2
        assert day["by_model"]["step-3.7-flash"]["prompt"] == 40
        assert day["by_model"]["fallback-model"]["completion"] == 3
        assert day["by_route"]["group:123"]["requests"] == 2
        assert day["by_route"]["private:456"]["prompt"] == 10
        # embedding 不进明细（守卫：实现若把 embedding 也 bump by_model 则此处失败）
        assert "bge-m3" not in day["by_model"]
        assert "bge-m3" not in day["by_route"]
        assert len(day["by_route"]) == 2

    def test_old_ledger_without_breakdown_keys(self, tmp_path):
        """旧账本（无 by_model/by_route）读取不崩，按空明细兜底。"""
        day = {
            "prompt": 5,
            "completion": 3,
            "embedding_tokens": 1,
            "chat_requests": 1,
            "embedding_requests": 1,
        }
        (tmp_path).mkdir(exist_ok=True)
        (tmp_path / "usage-2026-08.json").write_text(
            json.dumps({"days": {"2026-08-01": day}}), encoding="utf-8"
        )
        b = CostBudget(root=tmp_path)
        today = b.today()
        assert today["by_model"] == {} and today["by_route"] == {}

    def test_total_accumulates_across_months(self, tmp_path):
        (tmp_path).mkdir(exist_ok=True)
        (tmp_path / "usage-2026-08.json").write_text(
            json.dumps(
                {
                    "days": {
                        "2026-08-01": {
                            "prompt": 100,
                            "completion": 50,
                            "embedding_tokens": 10,
                            "chat_requests": 4,
                            "embedding_requests": 2,
                            "by_model": {
                                "m1": {"prompt": 100, "completion": 50, "requests": 4}
                            },
                            "by_route": {
                                "group:1": {
                                    "prompt": 100,
                                    "completion": 50,
                                    "requests": 4,
                                }
                            },
                        }
                    }
                }
            ),
            encoding="utf-8",
        )
        b = CostBudget(root=tmp_path)
        b.record("chat", 30, 20, model="m2", route="private:2")
        total = b.total()
        assert total["prompt"] == 130 and total["completion"] == 70
        assert total["chat_requests"] == 5
        assert total["by_model"]["m1"]["requests"] == 4
        assert total["by_model"]["m2"]["prompt"] == 30
        assert total["by_route"]["group:1"]["completion"] == 50
        assert total["by_route"]["private:2"]["requests"] == 1

    def test_record_chat_usage_reads_contextvar_route(self, tmp_path, monkeypatch):
        """record_chat_usage 的路由取 contextvar（engine.run 设置）。"""
        import agentcore.budget as mod

        b = CostBudget(root=tmp_path)
        monkeypatch.setattr(mod, "_default", b)
        token = mod.current_route.set("group:999")
        try:
            mod.record_chat_usage(
                {"prompt_tokens": 10, "completion_tokens": 5}, model="m"
            )
        finally:
            mod.current_route.reset(token)
        assert b.today()["by_route"]["group:999"]["requests"] == 1


# ==========================================================================
# L21（REVIEW-6ec3f7c..a36ea1d）：非对话轮次的 chat 调用也要有路由标签
#
# 旧实现只有 engine.run 设 current_route，而蒸馏/人格成长的 LLM 调用同样计入
# chat_requests → /usage 里「对话请求」与「按路由之和」对不上账。
# ==========================================================================


class TestRouteContext:
    def test_sets_and_resets(self):
        from agentcore.budget import current_route, route_context

        assert current_route.get() is None
        with route_context("kb:distill"):
            assert current_route.get() == "kb:distill"
        assert current_route.get() is None, "退出后必须还原，避免污染后续调用"

    def test_nested_restores_outer(self):
        from agentcore.budget import current_route, route_context

        with route_context("outer"):
            with route_context("inner"):
                assert current_route.get() == "inner"
            assert current_route.get() == "outer"

    def test_recorded_usage_lands_in_by_route(self, tmp_path):
        """带 route 的记录必须写进 by_route，且与 chat_requests 对平。"""
        from agentcore.budget import CostBudget, record_chat_usage

        b = CostBudget(root=tmp_path)
        import agentcore.budget as bmod
        from agentcore.budget import route_context

        old = bmod._default
        bmod._default = b
        try:
            with route_context("kb:distill"):
                record_chat_usage(
                    {"prompt_tokens": 10, "completion_tokens": 5}, model="m"
                )
        finally:
            bmod._default = old
        today = b.today()
        assert today["chat_requests"] == 1
        assert sum(i["requests"] for i in today["by_route"].values()) == 1
        assert "kb:distill" in today["by_route"]

    def test_route_recorded_without_context_is_absent_from_by_route(self, tmp_path):
        """没有 route 上下文时只计 chat_requests —— 这正是"对不上账"的成因。"""
        import agentcore.budget as bmod
        from agentcore.budget import CostBudget, record_chat_usage

        b = CostBudget(root=tmp_path)
        old = bmod._default
        bmod._default = b
        try:
            record_chat_usage({"prompt_tokens": 1, "completion_tokens": 1}, model="m")
        finally:
            bmod._default = old
        today = b.today()
        assert today["chat_requests"] == 1
        assert today["by_route"] == {}


class TestDailySeries:
    """总览折线图数据源：最近 N 天逐日用量，缺失日期补 0、跨月可读。"""

    @staticmethod
    def _write(root, month, days):
        root.mkdir(parents=True, exist_ok=True)
        (root / f"usage-{month}.json").write_text(
            json.dumps({"days": days}), encoding="utf-8"
        )

    def test_cross_month_fill_and_sums(self, tmp_path, monkeypatch):
        monkeypatch.setattr(budget_mod.tz, "today_date", lambda: date(2026, 3, 2))
        self._write(
            tmp_path,
            "2026-02",
            {
                "2026-02-27": {
                    "prompt": 10,
                    "completion": 5,
                    "chat_requests": 2,
                    "embedding_tokens": 3,
                    "embedding_requests": 1,
                },
                "2026-02-28": {"prompt": 7, "completion": 3, "chat_requests": 1},
            },
        )
        self._write(
            tmp_path,
            "2026-03",
            {
                "2026-03-02": {
                    "prompt": 100,
                    "completion": 50,
                    "chat_requests": 4,
                    "embedding_tokens": 9,
                    "embedding_requests": 2,
                }
            },
        )
        series = CostBudget(root=tmp_path).daily_series(4)
        assert [r["date"] for r in series] == [
            "2026-02-27",
            "2026-02-28",
            "2026-03-01",
            "2026-03-02",
        ]
        assert series[0]["total"] == 15 and series[0]["chat_requests"] == 2
        assert series[0]["embedding_tokens"] == 3
        # 03-01 账本缺失：补 0，而不是从序列里消失
        assert series[2] == {
            "date": "2026-03-01",
            "prompt": 0,
            "completion": 0,
            "total": 0,
            "chat_requests": 0,
            "embedding_tokens": 0,
            "embedding_requests": 0,
        }
        assert series[3]["total"] == 150
        assert series[3]["embedding_requests"] == 2

    def test_nonpositive_days_is_empty(self, tmp_path):
        b = CostBudget(root=tmp_path)
        assert b.daily_series(0) == []
        assert b.daily_series(-3) == []

    def test_corrupt_month_skipped_and_bad_values_zeroed(self, tmp_path, monkeypatch):
        monkeypatch.setattr(budget_mod.tz, "today_date", lambda: date(2026, 4, 1))
        (tmp_path / "usage-2026-03.json").write_text("{broken", encoding="utf-8")
        self._write(
            tmp_path,
            "2026-04",
            {
                "2026-04-01": {
                    "prompt": True,  # bool 不得当 int 累计
                    "completion": "9",  # 字符串同理
                    "chat_requests": 2,
                    "embedding_tokens": None,
                }
            },
        )
        series = CostBudget(root=tmp_path).daily_series(2)
        assert len(series) == 2
        assert series[1]["total"] == 0
        assert series[1]["chat_requests"] == 2
        assert series[0]["total"] == 0
