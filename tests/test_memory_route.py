"""长期记忆自助命令（/memory）：查看 / 删除 / 清空的权限与确认语义。

存储层契约在 tests/test_store_contract.py；本文件锁平台接线：CLI 解析、
「只能操作自己」、**当前会话作用域**（REVIEW-ee39c8e..e55cab5 M1：群里
不得回显私聊/其他群的事实）、清空两段确认与过期、加载器接线（L5）。
"""

from __future__ import annotations

import asyncio
import importlib
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest
from nonebot.adapters.onebot.v11 import GroupMessageEvent, PrivateMessageEvent
from nonebot.exception import FinishedException

from agentcore.memory.store import InMemoryMemoryStore

memory_route = None


@pytest.fixture(scope="module", autouse=True)
def _load_memory_route():
    global memory_route
    import nonebot

    nonebot.init(_env_file=None, superusers={"10000"})
    memory_route = importlib.import_module("plugins.qq_agent_adapter.memory_route")


class _FakeMatcher:
    def __init__(self):
        self.finished = None

    async def finish(self, msg=None, **kwargs):
        self.finished = msg
        raise FinishedException


class _FakeDriver:
    def __init__(self, store):
        self._agent_memory = store


def _event(text: str, user_id: int = 10000) -> PrivateMessageEvent:
    segs = [{"type": "text", "data": {"text": text}}]
    return PrivateMessageEvent.parse_obj(
        {
            "time": 0,
            "self_id": 1,
            "post_type": "message",
            "sub_type": "friend",
            "user_id": user_id,
            "message_type": "private",
            "message_id": 1,
            "message": segs,
            "original_message": segs,
            "raw_message": text,
            "font": 0,
            "sender": {"user_id": user_id, "nickname": ""},
            "to_me": False,
            "reply": None,
        }
    )


def _group_event(
    text: str, user_id: int = 10000, group_id: int = 456
) -> GroupMessageEvent:
    segs = [{"type": "text", "data": {"text": text}}]
    return GroupMessageEvent.parse_obj(
        {
            "time": 0,
            "self_id": 1,
            "post_type": "message",
            "sub_type": "group",
            "user_id": user_id,
            "message_type": "group",
            "message_id": 1,
            "group_id": group_id,
            "message": segs,
            "original_message": segs,
            "raw_message": text,
            "font": 0,
            "sender": {"user_id": user_id, "nickname": "", "card": ""},
            "to_me": False,
            "reply": None,
            "anonymous": None,
        }
    )


async def _save(
    store: InMemoryMemoryStore,
    user_id: str,
    content: str,
    group_id: str | None = None,
    embedding: list[float] | None = None,
) -> int:
    """按会话键写一条事实；返回事实 id。"""
    session_id = await store.resolve_session(user_id, group_id)
    await store.save_fact(
        user_id,
        content,
        embedding or [1.0, 0.0],
        source="chat",
        session_id=session_id,
    )
    items = await store.list_facts_detailed(user_id, session_id=session_id)
    return next(int(it["id"]) for it in items if it["content"] == content)


async def _run_event(monkeypatch, store, event) -> str:
    matcher = _FakeMatcher()
    monkeypatch.setattr(memory_route, "memory_cmd", matcher)
    monkeypatch.setattr(memory_route, "is_allowed", lambda e: True)
    monkeypatch.setattr(memory_route, "_get_driver", lambda: _FakeDriver(store))
    with pytest.raises(FinishedException):
        await memory_route.handle_memory(event)
    return str(matcher.finished)


async def _run(monkeypatch, store, text: str, user_id: int = 10000) -> str:
    return await _run_event(monkeypatch, store, _event(text, user_id))


@pytest.fixture
def store():
    return InMemoryMemoryStore()


@pytest.fixture(autouse=True)
def _clean_pending():
    memory_route._pending_clear.clear()
    memory_route._clear_locks.clear()
    memory_route._list_cursors.clear()
    memory_route._user_labels.clear()
    yield
    memory_route._pending_clear.clear()
    memory_route._clear_locks.clear()
    memory_route._list_cursors.clear()
    memory_route._user_labels.clear()


@pytest.mark.asyncio
async def test_list_shows_only_own_facts(monkeypatch, store):
    await _save(store, "10000", "喜欢猫")
    await _save(store, "20000", "别人的秘密")

    msg = await _run(monkeypatch, store, "/memory")

    assert "喜欢猫" in msg
    assert "别人的秘密" not in msg, "不得列出他人的事实"
    assert "#1" in msg, "必须给出可删除的 id"
    assert "/memory forget" in msg


@pytest.mark.asyncio
async def test_list_is_scoped_to_current_session(monkeypatch, store):
    """M1：群里不得回显私聊/其他群的事实正文。"""
    await _save(store, "10000", "私聊的秘密")
    await _save(store, "10000", "群A的秘密", group_id="111")
    await _save(store, "10000", "群B的日常", group_id="222")

    private_msg = await _run(monkeypatch, store, "/memory")
    assert "私聊的秘密" in private_msg
    assert "群A的秘密" not in private_msg
    assert "群B的日常" not in private_msg

    group_a = await _run_event(
        monkeypatch, store, _group_event("/memory", group_id=111)
    )
    assert "群A的秘密" in group_a
    assert "私聊的秘密" not in group_a, "群聊不得回显私聊事实"
    assert "群B的日常" not in group_a, "群聊不得回显其他群的事实"

    group_b = await _run_event(
        monkeypatch, store, _group_event("/memory", group_id=222)
    )
    assert "群B的日常" in group_b
    assert "群A的秘密" not in group_b


@pytest.mark.asyncio
async def test_forget_cannot_cross_session(monkeypatch, store):
    """M1：群里的 /memory forget 不得删掉私聊事实。"""
    private_id = await _save(store, "10000", "私聊的秘密")

    msg = await _run_event(
        monkeypatch,
        store,
        _group_event(f"/memory forget {private_id}", group_id=111),
    )

    assert "没有找到" in msg
    assert "私聊的秘密" in await store.list_facts("10000"), "跨会话删除必须失败"

    # 本会话内仍可正常删除
    group_id = await _save(store, "10000", "群A的秘密", group_id="111")
    done = await _run_event(
        monkeypatch, store, _group_event(f"/memory forget {group_id}", group_id=111)
    )
    assert "已删除" in done
    assert "群A的秘密" not in await store.list_facts("10000")


@pytest.mark.asyncio
async def test_list_shows_tier_label(monkeypatch, store):
    """保留档位可见：用户要能看出哪条已经很久没被确认（冷档仍可查看/删除）。"""
    session_id = await store.resolve_session("10000", None)
    await store.save_fact(
        "10000",
        "很久以前的偏好",
        [1.0, 0.0],
        source="chat",
        session_id=session_id,
        created_at=time.time() - 400 * 86400,
    )
    await store.save_fact(
        "10000",
        "刚说过的事",
        [0.0, 1.0],
        source="chat",
        session_id=session_id,
    )

    msg = await _run(monkeypatch, store, "/memory")

    assert "[冷]" in msg
    assert "[热]" in msg
    assert "很久以前的偏好" in msg, "冷档仍必须可见，只是排序靠后"


@pytest.mark.asyncio
async def test_empty_list_explains(monkeypatch, store):
    msg = await _run(monkeypatch, store, "/memory")
    assert "还没有长期记忆" in msg


@pytest.mark.asyncio
async def test_forget_own_fact(monkeypatch, store):
    fact_id = await _save(store, "10000", "喜欢猫")

    msg = await _run(monkeypatch, store, f"/memory forget {fact_id}")

    assert "已删除" in msg
    assert await store.list_facts("10000") == []


@pytest.mark.asyncio
async def test_forget_cannot_touch_other_user(monkeypatch, store):
    other_id = await _save(store, "20000", "别人的秘密")

    msg = await _run(monkeypatch, store, f"/memory forget {other_id}")

    assert "没有找到" in msg
    assert await store.list_facts("20000") == ["别人的秘密"], "跨用户删除必须失败"


@pytest.mark.asyncio
async def test_forget_rejects_bad_id(monkeypatch, store):
    msg = await _run(monkeypatch, store, "/memory forget abc")
    assert "用法" in msg


@pytest.mark.asyncio
async def test_clear_requires_matching_confirmation(monkeypatch, store):
    await store.save_fact("10000", "事实一", [1.0, 0.0])
    await store.save_fact("10000", "事实二", [0.0, 1.0])
    await store.save_fact("20000", "别人的秘密", [1.0, 0.0])

    first = await _run(monkeypatch, store, "/memory clear")
    assert "确认" in first and "/memory clear" in first
    assert len(await store.list_facts("10000")) == 2, "第一段不得删除"

    wrong = await _run(monkeypatch, store, "/memory clear WRONG1")
    assert "无效" in wrong
    assert len(await store.list_facts("10000")) == 2

    code = re.search(r"/memory clear ([0-9A-F]{6})", first).group(1)
    done = await _run(monkeypatch, store, f"/memory clear {code}")
    assert "已清空 2 条" in done
    assert await store.list_facts("10000") == []
    assert await store.list_facts("20000") == ["别人的秘密"], "清空不得越用户"

    reused = await _run(monkeypatch, store, f"/memory clear {code}")
    assert "无效" in reused, "确认码一次性"


@pytest.mark.asyncio
async def test_expired_confirmation_is_rejected(monkeypatch, store):
    await store.save_fact("10000", "事实", [1.0, 0.0])
    memory_route._pending_clear["10000"] = ("ABC123", time.monotonic() - 1)

    msg = await _run(monkeypatch, store, "/memory clear ABC123")

    assert "过期" in msg
    assert await store.list_facts("10000") == ["事实"]


@pytest.mark.asyncio
async def test_confirmation_survives_store_failure(monkeypatch, store):
    """L11：清空失败不得吃掉确认码（TTL 内可重试）。"""
    await _save(store, "10000", "事实")
    first = await _run(monkeypatch, store, "/memory clear")
    code = re.search(r"/memory clear ([0-9A-F]{6})", first).group(1)

    calls = {"n": 0}
    original = store.clear_facts

    async def flaky(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("db down")
        return await original(*args, **kwargs)

    monkeypatch.setattr(store, "clear_facts", flaky)
    failed = await _run(monkeypatch, store, f"/memory clear {code}")
    assert "失败" in failed
    assert await store.list_facts("10000") == ["事实"]

    done = await _run(monkeypatch, store, f"/memory clear {code}")
    assert "已清空 1 条" in done
    assert await store.list_facts("10000") == []


@pytest.mark.asyncio
async def test_acl_denied(monkeypatch, store):
    called = []

    async def fake_deny(matcher, event, message):
        called.append(message)
        raise FinishedException

    monkeypatch.setattr(memory_route, "is_allowed", lambda e: False)
    monkeypatch.setattr(memory_route, "deny", fake_deny)
    monkeypatch.setattr(memory_route, "_get_driver", lambda: _FakeDriver(store))
    with pytest.raises(FinishedException):
        await memory_route.handle_memory(_event("/memory"))
    assert called == ["无权限"]


def test_alias_and_unknown_command():
    assert memory_route.parse_memory_cmd("/记忆") == ("list", "")
    assert memory_route.parse_memory_cmd("/memory rm 3") == ("forget", "3")
    assert memory_route.parse_memory_cmd("/memory 随便") == ("随便", "")


# ==========================================================================
# 记忆删除任务：分页（第 21 条起必须能定位并删除）+ 结构化审计（不含正文/QQ 号）
# ==========================================================================


def test_bare_number_parses_as_page():
    assert memory_route.parse_memory_cmd("/memory 2") == ("list", "2")
    assert memory_route.parse_memory_cmd("/memory list 3") == ("list", "3")
    assert memory_route.parse_memory_cmd("/memory ls 3") == ("list", "3")
    assert memory_route.parse_memory_cmd("/memory") == ("list", "")


@pytest.mark.asyncio
async def test_list_paginates_and_second_page_is_deletable(monkeypatch, store):
    """只列 20 条时，第 21 条起必须能翻页看到并删除（否则等于删不掉）。"""
    for i in range(25):
        await _save(store, "10000", f"事实{i:02d}")

    first = await _run(monkeypatch, store, "/memory")
    assert "事实24" in first and "事实05" in first, "第一页 = 最新 20 条"
    assert "事实04" not in first, "第一页不得超页"
    assert "/memory 2" in first, "有下一页时必须给出翻页提示"

    second = await _run(monkeypatch, store, "/memory 2")
    assert "事实04" in second and "事实00" in second
    assert "事实24" not in second, "第二页不得重复第一页"

    # 第二页给出的 id 必须真的能删（这是分页的最终目的）
    old_id = next(
        int(it["id"])
        for it in await store.list_facts_detailed("10000")
        if it["content"] == "事实00"
    )
    done = await _run(monkeypatch, store, f"/memory forget {old_id}")
    assert "已删除" in done
    assert "事实00" not in await store.list_facts("10000")


@pytest.mark.asyncio
async def test_pagination_is_stable_under_concurrent_insert_and_delete(
    monkeypatch, store
):
    """REVIEW-410762e..workdir M3：翻页用逐页游标，不受新写入/删除影响。"""
    for i in range(25):
        await _save(store, "10000", f"事实{i:02d}")

    first = await _run(monkeypatch, store, "/memory")
    assert "事实24" in first and "事实05" in first
    latest_id = max(int(it["id"]) for it in await store.list_facts_detailed("10000"))
    await store.delete_fact("10000", latest_id)
    for i in range(21):
        await _save(store, "10000", f"新事实{i:02d}")

    second = await _run(monkeypatch, store, "/memory 2")
    ids = {int(match) for match in re.findall(r"#(\d+)", second)}
    assert ids == set(range(1, 6)), "第二页不得重复/漏掉第一页之前的旧事实"
    assert "新事实" not in second
    assert "事实24" not in second


class _TailPageStore:
    async def resolve_session(self, _user_id, _group_id):
        return "session"

    async def list_facts_detailed(self, _user_id, **kwargs):
        return [
            {"id": 20000 - i, "content": f"事实{i}", "source": "", "created_at": 0.0}
            for i in range(kwargs["limit"])
        ]


@pytest.mark.asyncio
async def test_last_page_does_not_advertise_rejected_next_page(monkeypatch):
    """REVIEW-410762e..workdir L1：第 1000 页不能再提示被上限拒绝的 1001。"""
    msg = await _run_event(monkeypatch, _TailPageStore(), _event("/memory 1000"))
    assert "第 1000 页" in msg
    assert "下一页" not in msg


@pytest.mark.asyncio
async def test_user_label_is_stable_opaque_and_distinct():
    """REVIEW-410762e..workdir M4：不能复用可枚举的 4 位哈希。"""
    label = memory_route._user_label("10000")
    assert memory_route._user_label("10000") == label
    assert label != memory_route._user_label("10001")
    assert re.fullmatch(r"用户 #[A-Za-z]{24}", label)
    assert "10000" not in label


@pytest.mark.asyncio
async def test_clear_confirmation_is_consumed_atomically(monkeypatch):
    """REVIEW-410762e..workdir M5：同一确认码并发只能执行一次删除。"""
    started = asyncio.Event()
    release = asyncio.Event()
    calls: list[str] = []

    class SlowStore:
        async def clear_facts(self, user_id):
            calls.append(user_id)
            started.set()
            await release.wait()
            return 1

    memory_route._pending_clear["10000"] = ("ABC123", time.monotonic() + 60)
    matchers = [_FakeMatcher(), _FakeMatcher()]
    tasks = [
        asyncio.create_task(
            memory_route._clear_facts(
                m, _event("/memory clear ABC123"), SlowStore(), "ABC123"
            )
        )
        for m in matchers
    ]
    await started.wait()
    release.set()
    results = await asyncio.gather(*tasks, return_exceptions=True)

    assert calls == ["10000"]
    assert memory_route._pending_clear.get("10000") is None
    assert sum(isinstance(r, FinishedException) for r in results) == 2


@pytest.mark.asyncio
async def test_invalid_page_is_rejected(monkeypatch, store):
    await _save(store, "10000", "喜欢猫")

    for bad in ("/memory 0", "/memory list abc", "/memory 999999999"):
        msg = await _run(monkeypatch, store, bad)
        assert "用法" in msg or "超出范围" in msg, bad
    assert await store.list_facts("10000") == ["喜欢猫"], "非法页码不得有任何副作用"


@pytest.mark.asyncio
async def test_page_beyond_range_explains(monkeypatch, store):
    await _save(store, "10000", "喜欢猫")

    msg = await _run(monkeypatch, store, "/memory 3")

    assert "第 3 页" in msg
    assert "没有" in msg
    assert "/memory" in msg


@pytest.mark.asyncio
async def test_pagination_stays_in_current_session(monkeypatch, store):
    """翻页不得把私聊/其他群的事实带到群里。"""
    for i in range(3):
        await _save(store, "10000", f"私聊{i}")
    for i in range(25):
        await _save(store, "10000", f"群A{i:02d}", group_id="111")

    page2 = await _run_event(
        monkeypatch, store, _group_event("/memory 2", group_id=111)
    )
    assert "群A" in page2
    assert "群A00" in page2 and "群A04" in page2, "第二页必须正好是第 21-25 条"
    assert "群A05" not in page2
    assert "私聊" not in page2, "翻页不得越出当前会话"


@pytest.mark.asyncio
async def test_forget_records_audit_without_content_or_qq(monkeypatch, store):
    import json

    from agentcore import diagnostics

    diagnostics.clear()
    fact_id = await _save(store, "10000", "CANARY-私密内容")

    msg = await _run(monkeypatch, store, f"/memory forget {fact_id}")

    assert "已删除" in msg
    events = [e for e in diagnostics.recent(limit=10) if e["kind"] == "memory_forget"]
    assert len(events) == 1
    event = events[0]
    assert event["fact_id"] == fact_id
    assert event["hit"] is True
    assert str(event["user_label"]).startswith("用户 #")
    blob = json.dumps(diagnostics.recent(limit=10), ensure_ascii=False, default=str)
    assert "CANARY" not in blob, "审计不得携带事实正文"
    assert "10000" not in blob, "审计不得携带 QQ 号"


@pytest.mark.asyncio
async def test_audit_failure_does_not_block_delete(monkeypatch, store):
    """REVIEW-410762e..workdir L3：审计异常不得让用户删除失败。"""
    from agentcore import diagnostics

    fact_id = await _save(store, "10000", "需要删除的事实")

    def boom(*_args, **_kwargs):
        raise RuntimeError("diagnostics down")

    monkeypatch.setattr(diagnostics, "record", boom)
    msg = await _run(monkeypatch, store, f"/memory forget {fact_id}")
    assert "已删除" in msg
    assert await store.list_facts("10000") == []


@pytest.mark.asyncio
async def test_forget_miss_is_audited_too(monkeypatch, store):
    from agentcore import diagnostics

    diagnostics.clear()
    msg = await _run(monkeypatch, store, "/memory forget 4242")

    assert "没有找到" in msg
    events = [e for e in diagnostics.recent(limit=10) if e["kind"] == "memory_forget"]
    assert len(events) == 1 and events[0]["hit"] is False


@pytest.mark.asyncio
async def test_clear_records_audit_without_content_or_qq(monkeypatch, store):
    import json

    from agentcore import diagnostics

    diagnostics.clear()
    await _save(store, "10000", "CANARY-私密内容")
    await _save(store, "10000", "CANARY-第二条")
    first = await _run(monkeypatch, store, "/memory clear")
    code = re.search(r"/memory clear ([0-9A-F]{6})", first).group(1)

    done = await _run(monkeypatch, store, f"/memory clear {code}")

    assert "已清空 2 条" in done
    events = [e for e in diagnostics.recent(limit=10) if e["kind"] == "memory_clear"]
    assert len(events) == 1
    assert events[0]["removed"] == 2
    blob = json.dumps(diagnostics.recent(limit=10), ensure_ascii=False, default=str)
    assert "CANARY" not in blob
    assert "10000" not in blob


@pytest.mark.asyncio
async def test_clear_receipt_counts_facts_written_after_confirmation(
    monkeypatch, store
):
    """竞态收口：回执条数必须来自实际 DELETE，确认码发出后写入的记忆同样被清空。"""
    await _save(store, "10000", "确认前")
    first = await _run(monkeypatch, store, "/memory clear")
    code = re.search(r"/memory clear ([0-9A-F]{6})", first).group(1)
    await _save(store, "10000", "确认后写入")

    done = await _run(monkeypatch, store, f"/memory clear {code}")

    assert "已清空 2 条" in done
    assert await store.list_facts("10000") == []
    assert "正在处理中的对话" in first, "回执必须如实说明在飞抽取的竞态"


# ==========================================================================
# L5（REVIEW-ee39c8e..e55cab5）：/memory 是模块级 on_command 注册，必须由
# _load_plugin_modules() import；漏接线时命令静默不存在（与 2026-09-30
# /reboot 漏接线同类）。子进程从零 init，唯一导入路径就是加载器——本进程
# 已 import 过模块，同进程断言对「加载器漏 import」不敏感。
# ==========================================================================

_LOADER_SCRIPT = """
import os
os.environ["SUPERUSERS"] = '["10000"]'
from nonebot import init, get_driver
from nonebot.adapters.onebot.v11 import Adapter
init(); get_driver().register_adapter(Adapter)
import plugins.qq_agent_adapter as pkg
pkg._load_plugin_modules()
from nonebot.rule import TrieRule
print("MEMORY_ROUTE:", pkg.memory_route is not None)
for prefix in ("/memory", "/记忆"):
    print("PREFIX:", prefix, prefix in TrieRule.prefix)
"""


def test_memory_module_loaded_by_plugin_loader():
    proc = subprocess.run(
        [sys.executable, "-c", _LOADER_SCRIPT],
        cwd=Path(__file__).resolve().parent.parent,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr[-2000:]
    assert "MEMORY_ROUTE: True" in proc.stdout, proc.stdout
    for prefix in ("/memory", "/记忆"):
        assert f"PREFIX: {prefix} True" in proc.stdout, (prefix, proc.stdout)
