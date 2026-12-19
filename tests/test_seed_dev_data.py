"""scripts/seed_dev_data.py 的单测：库名闸门、确定性、时间分布。

真正写库不在单测里跑（会碰 PostgreSQL）；这里锁的是「会不会误写生产库」与
「同一 seed 是否复现同一批数据」——这两条错了，开发库就会变成第二个生产副本，
或者每次 seed 出来的分布都不一样、无法复现问题。
"""

from __future__ import annotations

import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load():
    spec = importlib.util.spec_from_file_location(
        "seed_dev_data", ROOT / "scripts" / "seed_dev_data.py"
    )
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


seed = _load()


def _build(**over):
    kwargs = {
        "seed": 7,
        "users": 5,
        "sessions_per_user": 2,
        "facts": 20,
        "messages": 30,
        "kb_sources": 2,
        "kb_chunks": 10,
        "days": 365,
        "dim": 8,
        "now": 1_800_000_000.0,
    }
    kwargs.update(over)
    return seed.build_dataset(**kwargs)


class TestGuard:
    def test_rejects_production_like_names(self):
        for name in ("qqagent", "yunbot", "postgres"):
            url = f"postgresql://u:p@127.0.0.1:5432/{name}"
            assert seed.guard_url(url), f"{name} 必须被拒绝"

    def test_rejects_marker_substrings(self):
        for name in ("latest", "contest", "devil", "qqagent_production"):
            url = f"postgresql://u:p@127.0.0.1:5432/{name}"
            assert seed.guard_url(url), f"{name} 不得被子串误放行"

    def test_allows_dev_names(self):
        for name in (
            "qqagent_dev",
            "dev_qqagent",
            "yunbot_scratch",
            "qqagent_test",
            "qqagent-test",
        ):
            url = f"postgresql://u:p@127.0.0.1:5432/{name}"
            assert seed.guard_url(url) is None, f"{name} 应该放行"

    def test_requires_database_name(self):
        assert seed.guard_url("postgresql://u:p@127.0.0.1:5432/")

    def test_empty_url_refused(self):
        assert seed.guard_url("")


class TestDimensionDefault:
    def test_seed_passes_explicit_dim_verification(self, monkeypatch):
        """REVIEW-410762e..workdir M6：开发 seed 显式维度不得被默认 False 拦截。"""
        import asyncio

        import agentcore.memory.store as memory_store

        captured = {}

        class _CM:
            def __init__(self, value):
                self.value = value

            async def __aenter__(self):
                return self.value

            async def __aexit__(self, *_exc):
                return False

        class _Conn:
            def transaction(self):
                return _CM(self)

        class _Pool:
            def acquire(self):
                return _CM(_Conn())

        class _Store:
            def __init__(self, url, **kwargs):
                captured.update(kwargs)

            async def init(self):
                pass

            @property
            def pool(self):
                return _Pool()

            async def aclose(self):
                pass

        monkeypatch.setattr(memory_store, "PgMemoryStore", _Store)
        data = {
            "sessions": [],
            "messages": [],
            "facts": [],
            "kb_sources": [],
            "kb_chunks": [],
        }
        asyncio.run(seed._seed("postgresql://unused/dev", 8, data, truncate=False))
        assert captured == {"dim": 8, "dim_verified": True}

    def test_default_dim_matches_embedding_client(self, monkeypatch):
        from agentcore.embedding.client import DEFAULT_DIM

        monkeypatch.delenv("EMBEDDING_DIM", raising=False)
        monkeypatch.setattr(seed, "_read_env_file", lambda: {})
        assert seed._resolve_dim(None) == DEFAULT_DIM == 2048


class TestDataset:
    def test_same_seed_is_reproducible(self):
        a = _build()
        b = _build()
        assert a["facts"] == b["facts"]
        assert a["messages"] == b["messages"]
        assert [s["user_id"] for s in a["sessions"]] == [
            s["user_id"] for s in b["sessions"]
        ]

    def test_different_seed_changes_data(self):
        a = _build()
        b = _build(seed=8)
        assert (a["facts"][0]["content"], a["facts"][0]["embedding"]) != (
            b["facts"][0]["content"],
            b["facts"][0]["embedding"],
        )

    def test_dim_respected(self):
        data = _build(dim=16)
        for f in data["facts"]:
            assert len(f["embedding"].strip("[]").split(",")) == 16

    def test_ages_stay_within_span(self):
        data = _build(days=100)
        for f in data["facts"]:
            age = (data["now"] - f["created_at"]) / 86400
            assert 0 <= age <= 100.001

    def test_tiers_cover_all_three(self):
        data = _build(facts=200, days=720)
        tiers = seed.tier_counts(data["facts"], data["now"])
        assert sum(tiers.values()) == 200
        assert all(v > 0 for v in tiers.values()), tiers
