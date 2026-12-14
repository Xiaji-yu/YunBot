"""Web 面板群统计视图。公共脚手架见 ``tests/web_support.py``。"""

from fastapi import FastAPI
from fastapi.testclient import TestClient

from plugins.qq_agent_adapter import web
from tests.web_support import _clean_env as _clean_env
from tests.web_support import _client as _client
from tests.web_support import _mount as _mount


class TestGroupStatsView:
    """群发言统计只读面：门禁 / 结构 / 无正文。

    来源：群发言榜+词云 AC 计划 §5-F。与其它 api 面同门禁（Bearer + CIDR）；
    响应只含聚合数据（条数/名片快照/词频/小时直方图）。
    """

    def _seed(self):
        import asyncio

        from agentcore.groupstats import ranking
        from agentcore.groupstats.store import InMemoryStatsStore

        store = InMemoryStatsStore()
        start, end = ranking.previous_week()
        asyncio.run(
            store.upsert_daily(
                [
                    {
                        "group_id": "456",
                        "user_id": f"u{i}",
                        "day": start,
                        "nickname": f"群友{i}",
                        "msgs": 10 - i,
                        "chars": 100,
                        "hours": {19: 5 - i},
                    }
                    for i in range(6)
                ]
            )
        )
        asyncio.run(
            store.upsert_words(
                [
                    # 旧口径落库的虚词/通用词：读取时必须被内容词过滤掉
                    {"group_id": "456", "day": start, "word": "就是", "count": 20},
                    {"group_id": "456", "day": start, "word": "真的", "count": 18},
                    {"group_id": "456", "day": start, "word": "东西", "count": 17},
                    {"group_id": "456", "day": start, "word": "服务器", "count": 9},
                    {"group_id": "456", "day": start, "word": "ai", "count": 8},
                    {"group_id": "456", "day": start, "word": "显卡", "count": 4},
                ]
            )
        )
        # 本周（进行中）：同群 + 一个只在本周出现的新群
        cur_start, _cur_end = ranking.current_week()
        asyncio.run(
            store.upsert_daily(
                [
                    {
                        "group_id": "456",
                        "user_id": "cu1",
                        "day": cur_start,
                        "nickname": "本周群友",
                        "msgs": 3,
                        "chars": 30,
                        "hours": {20: 3},
                    },
                    {
                        "group_id": "789",
                        "user_id": "nu1",
                        "day": cur_start,
                        "nickname": "新群群友",
                        "msgs": 2,
                        "chars": 20,
                        "hours": {21: 2},
                    },
                ]
            )
        )
        asyncio.run(
            store.upsert_words(
                [{"group_id": "456", "day": cur_start, "word": "本周词", "count": 2}]
            )
        )
        return store

    def test_endpoint_requires_token(self, monkeypatch):
        app = FastAPI()
        _mount(monkeypatch)
        assert web.mount_web(app) is True
        r = TestClient(app).get(f"{web.PREFIX}/api/group-stats")
        assert r.status_code == 401

    def test_endpoint_wrong_token_401(self, monkeypatch):
        app = FastAPI()
        _mount(monkeypatch)
        assert web.mount_web(app) is True
        r = TestClient(app, headers={"Authorization": "Bearer nope"}).get(
            f"{web.PREFIX}/api/group-stats"
        )
        assert r.status_code == 401

    def test_disabled_by_default(self, monkeypatch):
        app = FastAPI()
        _mount(monkeypatch)
        assert web.mount_web(app) is True
        c, _ = _client(app)
        r = c.get(f"{web.PREFIX}/api/group-stats")
        assert r.status_code == 200
        d = r.json()
        assert d["enabled"] is False
        assert d["groups"] == []

    def test_enabled_with_store(self, monkeypatch):
        app = FastAPI()
        _mount(monkeypatch)
        assert web.mount_web(app) is True
        monkeypatch.setenv("AGENT_GROUP_STATS", "1")
        store = self._seed()
        import types

        monkeypatch.setattr(
            "nonebot.get_driver",
            lambda: types.SimpleNamespace(_agent_group_stats_store=store),
        )
        c, _ = _client(app)
        r = c.get(f"{web.PREFIX}/api/group-stats")
        assert r.status_code == 200
        d = r.json()
        assert d["enabled"] is True
        assert d["window"]["start"] and d["window"]["end"]
        assert len(d["groups"]) == 1
        g = d["groups"][0]
        assert g["group_id"] == "456"
        assert g["window_total"] == sum(range(5, 11))  # 10+9+…+5
        assert len(g["top"]) == 5  # top_n 默认 5（AGENT_GROUP_STATS_TOP_N）
        assert g["top"][0]["nickname"] == "群友0"
        assert g["top"][0]["msgs"] == 10
        assert g["words"][0] == {"word": "服务器", "count": 9}
        assert {"word": "ai", "count": 8} in g["words"]
        assert all(x["word"] not in {"就是", "真的", "东西"} for x in g["words"]), (
            "旧数据里的虚词/通用词必须在读取时过滤"
        )
        assert g["hours"] == {"19": 15}  # 5+4+3+2+1+0
        # 上周 + 本周（进行中）同时返回
        wins = {w["key"]: w for w in d["windows"]}
        assert set(wins) == {"last", "current"}
        assert wins["last"]["start"] == d["window"]["start"]
        last = {x["group_id"]: x for x in wins["last"]["groups"]}
        cur = {x["group_id"]: x for x in wins["current"]["groups"]}
        assert last["456"]["msgs"] == sum(range(5, 11))
        assert cur["456"]["msgs"] == 3
        assert "789" in cur and "789" not in last, "只在本周出现的群也要显示"
        assert "本周" in wins["current"]["label"]

    def test_endpoint_caches_aggregates_for_ttl(self, monkeypatch):
        """5s 轮询不应每轮重跑每群多条聚合；TTL 内复用，过期后才重算。"""
        app = FastAPI()
        _mount(monkeypatch)
        assert web.mount_web(app) is True
        monkeypatch.setenv("AGENT_GROUP_STATS", "1")
        store = self._seed()
        import types

        monkeypatch.setattr(
            "nonebot.get_driver",
            lambda: types.SimpleNamespace(_agent_group_stats_store=store),
        )
        calls = 0
        orig = store.group_totals

        async def counted(*args, **kwargs):
            nonlocal calls
            calls += 1
            return await orig(*args, **kwargs)

        monkeypatch.setattr(store, "group_totals", counted)
        c, _ = _client(app)
        r1 = c.get(f"{web.PREFIX}/api/group-stats")
        assert r1.status_code == 200
        assert calls == 2  # 上周 + 本周各一次

        r2 = c.get(f"{web.PREFIX}/api/group-stats")
        assert r2.status_code == 200
        assert calls == 2, "TTL 内必须命中缓存"
        assert r2.json()["generated_at"] >= r1.json()["generated_at"]

        web._group_stats_cache["at"] -= web._GROUP_STATS_TTL + 1
        r3 = c.get(f"{web.PREFIX}/api/group-stats")
        assert r3.status_code == 200
        assert calls == 4, "TTL 过期后必须重新聚合"

    def test_response_has_no_secrets_or_message_text(self, monkeypatch):
        """web 面不变量：响应体不得含 api_key/base_url/消息正文。"""
        app = FastAPI()
        _mount(monkeypatch)
        assert web.mount_web(app) is True
        monkeypatch.setenv("AGENT_GROUP_STATS", "1")
        store = self._seed()
        import types

        monkeypatch.setattr(
            "nonebot.get_driver",
            lambda: types.SimpleNamespace(_agent_group_stats_store=store),
        )
        c, _ = _client(app)
        body = c.get(f"{web.PREFIX}/api/group-stats").text
        for forbidden in ("api_key", "base_url", "LLM_API_KEY"):
            assert forbidden not in body
        # 只应有聚合词，不应出现完整句子（词频表的词都是切分过的短词）
        assert "服务器" in body

    def test_page_has_stats_tab(self):
        """页面必须有群统计标签与渲染函数（前端接线回归锁）。"""
        assert 'id="tabStats"' in web._PAGE
        assert 'id="statsView"' in web._PAGE
        assert "api/group-stats" in web._PAGE
        assert "function renderStats" in web._PAGE
        assert "statsWindowBody" in web._PAGE
        assert "本周（进行中）" in web._PAGE
