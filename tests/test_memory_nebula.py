"""记忆星云：确定性布局 + 分层抽样配额。

为什么单独成文：布局是纯函数（计数 → 3D 坐标），最容易写成"看起来能动就行"。
这里钉住三条真正会出事的性质——**确定性**（刷新不能换一张图）、**全源覆盖**
（预算不够时不能让末尾的星系整块消失）、**零正文**（输入只有计数）。
"""

from __future__ import annotations

import hashlib
import json
import math

import pytest

from agentcore.memory.nebula import build_payload
from agentcore.memory.store import InMemoryMemoryStore, _nebula_quotas


def inventory(**over):
    base = {
        "facts": {
            "total": 3,
            "by_user": [
                {"key": "u1", "count": 2, "ids": [101, 102]},
                {"key": "u2", "count": 1, "ids": [103]},
            ],
        },
        "kb": {
            "total": 120,
            "sources": 3,
            "sampled": 30,
            "by_source": [
                {
                    "source_id": "1",
                    "count": 100,
                    "sampled": 20,
                    "ids": list(range(1, 21)),
                },
                {
                    "source_id": "2",
                    "count": 15,
                    "sampled": 7,
                    "ids": list(range(21, 28)),
                },
                {
                    "source_id": "3",
                    "count": 5,
                    "sampled": 3,
                    "ids": list(range(28, 31)),
                },
            ],
        },
        "sessions": {
            "total": 2,
            "by_session": [
                {"id": "1", "messages": 40, "scope": "private"},
                {"id": "2", "messages": 3, "scope": "group"},
            ],
        },
        "messages": {"total": 43},
        "users": {
            "total": 2,
            "by_user": [
                {
                    "key": "u1",
                    "token": "aaaaaaaaaaaaaaaa",
                    "facts": 2,
                    "sessions": 1,
                    "messages": 40,
                    "chat_count": 3,
                    "has_persona": True,
                    "has_growth": True,
                },
                {
                    "key": "u2",
                    "token": "bbbbbbbbbbbbbbbb",
                    "facts": 1,
                    "sessions": 1,
                    "messages": 3,
                    "chat_count": 0,
                    "has_persona": False,
                    "has_growth": False,
                },
            ],
        },
        "user_state": 2,
        "group_persona": 1,
        "dim": 1024,
    }
    base.update(over)
    return base


class TestQuotas:
    def test_every_source_gets_at_least_one_when_budget_allows(self):
        """81 个源、每源上限 40、总预算 3000：没有任何源被整块丢掉。"""
        totals = [5000] * 80 + [900]
        quotas = _nebula_quotas(totals, 40, 3000)
        assert sum(quotas) == 3000
        assert all(q >= 1 for q in quotas), "末尾的源必须至少分到 1 个点"
        assert all(q <= 40 for q in quotas)

    def test_quota_respects_each_source_total(self):
        quotas = _nebula_quotas([5, 0, 3, 100], 40, 100)
        assert quotas[1] == 0, "空源不该分到配额"
        assert quotas[0] == 5 and quotas[2] == 3, "不能超过该源自己的条数"
        assert sum(quotas) == 48

    def test_non_positive_budget_is_empty_not_full(self):
        assert _nebula_quotas([1, 2, 3], 40, 0) == [0, 0, 0]
        assert _nebula_quotas([1, 2, 3], 0, 100) == [0, 0, 0]
        assert _nebula_quotas([], 40, 100) == []

    def test_tiny_budget_still_covers_prefix(self):
        quotas = _nebula_quotas([10, 10, 10], 40, 2)
        assert quotas == [1, 1, 0]


class TestLayout:
    def test_payload_shape_and_counts(self):
        d = build_payload(inventory(), generated_at=1.0)
        assert d["generated_at"] == 1.0
        assert [t["key"] for t in d["tiers"]] == ["facts", "kb", "session", "user"]
        assert [t["count"] for t in d["tiers"]] == [3, 120, 43, 2]
        # 每颗恒星最多 5 颗卫星：3 facts + (5+5+3) kb + 2 会话恒星 +
        # (5+3) 会话卫星 + 2 用户记忆恒星
        assert len(d["points"]) == 3 + (5 + 5 + 3) + 2 + (5 + 3) + 2
        assert max(c["shown"] for c in d["clusters"] if c["tier"] != 3) <= 5
        assert d["db"]["kb_chunks"] == 120
        assert d["db"]["users"] == 2
        assert d["db"]["dim"] == 1024
        assert d["sampling"]["facts_shown"] == 3
        assert d["sampling"]["facts_per_user_limit"] == 40
        assert d["sampling"]["facts_max"] == 3000

    def test_every_tier_cluster_is_on_screen(self):
        d = build_payload(inventory(), generated_at=1.0)
        shown = {}
        for p in d["points"]:
            shown.setdefault(p[4], 0)
            shown[p[4]] += 1
        for idx, cluster in enumerate(d["clusters"]):
            assert shown.get(idx, 0) > 0, f"簇 {cluster['label']} 一个点都没有"

    def test_user_core_anchors_to_facts_cluster(self):
        d = build_payload(inventory(), generated_at=1.0)
        facts = [c for c in d["clusters"] if c["tier"] == 0]
        users = [(i, c) for i, c in enumerate(d["clusters"]) if c["tier"] == 3]
        assert len(users) == 2
        assert all(c["shown"] == 1 for _, c in users)
        expected = {}
        for row in inventory()["users"]["by_user"]:
            h = hashlib.blake2b(row["key"].encode(), digest_size=8).hexdigest()[:8]
            expected["用户 #" + h] = row["token"]
        for cid, user_cluster in users:
            match = next(c for c in facts if c["label"] == user_cluster["label"])
            assert [user_cluster[k] for k in ("x", "y", "z")] == [
                match[k] for k in ("x", "y", "z")
            ]
            point = next(p for p in d["points"] if p[4] == cid)
            assert point[3] == 3
            assert all(
                math.isclose(point[i], user_cluster[k], abs_tol=6e-4)
                for i, k in enumerate(("x", "y", "z"))
            )
            assert point[5] == expected[user_cluster["label"]]

    def test_clusters_are_planetary_systems(self):
        """每个簇由中心恒星和绕轨卫星组成，不再用高斯散点。"""
        d = build_payload(inventory(), generated_at=1.0)
        by_cid: dict[int, list[list]] = {}
        for p in d["points"]:
            by_cid.setdefault(p[4], []).append(p)

        def is_center(pt: list) -> bool:
            return all(math.isclose(pt[i], center[i], abs_tol=6e-4) for i in range(3))

        for cid, c in enumerate(d["clusters"]):
            pts = by_cid.get(cid, [])
            assert pts, f"簇 {c['label']} 没有星体"
            center = [c["x"], c["y"], c["z"]]
            if c["tier"] == 3:
                assert len(pts) == 1 and pts[0][3] == 3
                assert is_center(pts[0])
            elif c["tier"] == 2:
                star = [p for p in pts if p[3] == 2]
                assert len(star) == 1 and is_center(star[0])
                orbit = [p for p in pts if p[3] == 4]
                assert len(orbit) == c["shown"]
                assert all(math.dist(p[:3], center) > 0.005 for p in orbit), (
                    "时间轨道卫星应环绕会话恒星，而不是落在中心"
                )
            else:
                assert len(pts) <= 5, "每颗恒星最多 5 颗卫星"
                assert all(math.dist(p[:3], center) > 0.005 for p in pts), (
                    "长期事实/知识块应作为卫星落在簇核周围的轨道上"
                )

    def test_timeline_points_reference_their_session_cluster_and_are_distinct(self):
        """M80：时间轨道点复用会话簇的全局下标，同会话多颗轨道点坐标必须唯一。"""
        d = build_payload(inventory(), generated_at=1.0)
        timeline = [p for p in d["points"] if p[3] == 4]
        assert len(timeline) == 8, "两条会话分别产出 5 与 3 颗时间轨道点"
        coords = {tuple(p[:3]) for p in timeline}
        assert len(coords) == len(timeline), "同一会话的轨道点坐标必须互不相同"
        expected_messages = {
            "会话 #1": (1, 5),
            "会话 #2": (2, 3),
        }
        by_cluster: dict[int, list[list]] = {}
        for p in timeline:
            cluster = d["clusters"][p[4]]
            assert cluster["tier"] == 2, "时间轨道点应指向会话簇（全局 clusterIndex）"
            sid, expected_count = expected_messages[cluster["label"]]
            assert p[5] == sid
            by_cluster.setdefault(p[4], []).append(p)
        assert {
            d["clusters"][cid]["label"]: len(pts) for cid, pts in by_cluster.items()
        } == {
            "会话 #1": 5,
            "会话 #2": 3,
        }
        keys = {(p[3], p[4], p[5], p[0], p[1], p[2]) for p in timeline}
        assert len(keys) == len(timeline)

    def test_coordinates_are_normalised(self):
        d = build_payload(inventory(), generated_at=1.0)
        for p in d["points"]:
            assert all(-1.0 <= v <= 1.0 for v in p[:3]), p
            assert p[3] in (0, 1, 2, 3, 4)

    def test_layout_is_deterministic(self):
        a = build_payload(inventory(), generated_at=7.0)
        b = build_payload(inventory(), generated_at=7.0)
        assert json.dumps(a, sort_keys=True) == json.dumps(b, sort_keys=True)

    def test_layout_does_not_depend_on_generated_at(self):
        a = build_payload(inventory(), generated_at=1.0)
        b = build_payload(inventory(), generated_at=999.0)
        assert a["points"] == b["points"]
        assert a["clusters"] == b["clusters"]

    def test_empty_inventory_degrades_to_empty_payload(self):
        d = build_payload(
            {
                "facts": {"total": 0, "by_user": []},
                "kb": {"total": 0, "sources": 0, "sampled": 0, "by_source": []},
                "sessions": {"total": 0, "by_session": []},
                "messages": {"total": 0},
                "users": {"total": 0, "by_user": []},
                "user_state": 0,
                "group_persona": 0,
                "dim": 1024,
            },
            generated_at=1.0,
        )
        assert d["points"] == []
        assert d["clusters"] == []
        assert [t["count"] for t in d["tiers"]] == [0, 0, 0, 0]

    def test_user_labels_do_not_hide_other_users_facts(self):
        """L1：4 位短哈希碰撞时，用户恒星不得再吞掉另一用户的事实恒星。"""
        inv = inventory(
            facts={
                "total": 2,
                "by_user": [
                    {"key": "100075", "count": 1, "ids": [1]},
                    {"key": "100372", "count": 1, "ids": [2]},
                ],
            },
            users={
                "total": 2,
                "by_user": [
                    {
                        "key": "100075",
                        "token": "t" * 16,
                        "facts": 1,
                        "sessions": 0,
                        "messages": 0,
                        "chat_count": 0,
                        "has_persona": False,
                        "has_growth": False,
                    },
                    {
                        "key": "100372",
                        "token": "z" * 16,
                        "facts": 1,
                        "sessions": 0,
                        "messages": 0,
                        "chat_count": 0,
                        "has_persona": False,
                        "has_growth": False,
                    },
                ],
            },
        )
        d = build_payload(inv, generated_at=1.0)
        facts = [c for c in d["clusters"] if c["tier"] == 0]
        users = [c for c in d["clusters"] if c["tier"] == 3]
        assert len(users) == 2
        assert facts[0]["label"] != facts[1]["label"], "两个用户的标签仍碰撞"

    def test_user_core_top_n_is_deterministic_and_keeps_totals(self):
        """L5：核心星有界；总数不截断，按记忆量降序、同量按 key 稳定排序。"""
        rows = [
            {
                "key": f"u{i:04d}",
                "token": f"token-{i}",
                "facts": i % 3,
                "sessions": 0,
                "messages": 0,
                "chat_count": 0,
                "has_persona": False,
                "has_growth": False,
            }
            for i in range(2000)
        ]
        inv = inventory(
            facts={"total": 0, "by_user": []},
            sessions={"total": 0, "by_session": []},
            messages={"total": 0},
            users={"total": 2000, "by_user": rows},
            user_state=0,
        )
        d = build_payload(inv, generated_at=1.0)
        cores = [c for c in d["clusters"] if c["tier"] == 3]
        assert len(cores) == 512
        assert sum(1 for p in d["points"] if p[3] == 3) == 512
        assert d["tiers"][3]["count"] == 2000
        assert d["tiers"][3]["shown"] == 512
        assert d["db"]["users"] == 2000
        ranked = sorted(rows, key=lambda r: (-r["facts"], r["key"]))[:512]
        expected = [r["key"] for r in ranked]
        assert [c["label"] for c in cores] == [
            "用户 #" + hashlib.blake2b(key.encode(), digest_size=8).hexdigest()[:8]
            for key in expected
        ]
        assert [c["size"] for c in cores] == [max(1, r["facts"]) for r in ranked]
        assert d["sampling"]["user_core_shown"] == 512
        assert d["sampling"]["user_core_total"] == 2000
        assert d["sampling"]["user_core_limit"] == 512
        reversed_inv = {
            **inv,
            "users": {"total": 2000, "by_user": list(reversed(rows))},
        }
        assert (
            build_payload(reversed_inv, generated_at=1.0)["clusters"] == d["clusters"]
        )
        small = build_payload(inv, generated_at=1.0, user_core_limit=3)
        assert [c["label"] for c in small["clusters"] if c["tier"] == 3] == [
            c["label"] for c in cores[:3]
        ]
        assert small["tiers"][3]["count"] == 2000
        assert small["db"]["users"] == 2000

    def test_labels_never_contain_raw_user_id(self):
        """用户 QQ 号不能直接上图：标签只留不可逆的 8 位哈希前缀。"""
        inv = inventory(
            facts={
                "total": 1,
                "by_user": [{"key": "123456789", "count": 1, "ids": [7]}],
            },
            users={
                "total": 1,
                "by_user": [
                    {
                        "key": "123456789",
                        "token": "deadbeefdeadbeef",
                        "facts": 1,
                        "sessions": 0,
                        "messages": 0,
                        "chat_count": 0,
                        "has_persona": False,
                        "has_growth": False,
                    }
                ],
            },
        )
        d = build_payload(inv, generated_at=1.0)
        labels = " ".join(c["label"] for c in d["clusters"])
        assert "123456789" not in labels
        assert "123456789" not in json.dumps(d, ensure_ascii=False)
        assert "用户 #" in labels
        user_points = [p for p in d["points"] if p[3] == 3]
        assert user_points and user_points[0][5] == inv["users"]["by_user"][0]["token"]

    def test_payload_carries_no_content_fields(self):
        """布局层只认计数：把正文塞进输入也会被丢掉（结构上没有出口）。"""
        inv = inventory()
        inv["facts"]["by_user"][0]["content"] = "这是不该出现的正文"
        inv["users"]["by_user"][0]["persona"] = "这是不该出现的人格"
        d = build_payload(inv, generated_at=1.0)
        dumped = json.dumps(d, ensure_ascii=False)
        assert "不该出现" not in dumped
        assert "人格" not in dumped


class TestInventory:
    @pytest.mark.asyncio
    async def test_memory_store_counts_only(self):
        store = InMemoryMemoryStore()
        sid = await store.resolve_session("u1", None)
        await store.append_message(sid, "user", "CANARY-正文", None, None)
        await store.save_fact("u1", "用户住在北京", [0.1, 0.2], session_id=sid)
        await store.kb_add_source("资料", "text")
        await store.kb_add_chunks("1", ["a", "b", "c"], [[1.0], [1.0], [1.0]])
        inv = await store.nebula_inventory(per_source_limit=2, max_chunks=10)
        text = json.dumps(inv, ensure_ascii=False)
        assert "CANARY" not in text and "北京" not in text, "聚合结果不得包含正文"
        assert inv["facts"]["total"] == 1
        assert inv["kb"]["total"] == 3
        assert inv["kb"]["sampled"] == 2
        assert inv["messages"]["total"] == 1
        assert inv["dim"] == 0
        assert inv["users"]["total"] == 1
        assert inv["users"]["by_user"][0]["facts"] == 1
        assert inv["users"]["by_user"][0]["sessions"] == 1
        assert inv["users"]["by_user"][0]["messages"] == 1
        assert "用户住在北京" not in text and "CANARY" not in text

    @pytest.mark.asyncio
    async def test_fact_sampling_keeps_counts_and_caps_points(self):
        store = InMemoryMemoryStore()
        for uid, n in (("u1", 5), ("u2", 4), ("u3", 3)):
            for i in range(n):
                await store.save_fact(uid, f"fact-{uid}-{i}", [0.1])
        inv = await store.nebula_inventory(per_source_limit=2, max_chunks=5)
        rows = inv["facts"]["by_user"]
        assert [r["key"] for r in rows] == ["u1", "u2", "u3"]
        assert [r["count"] for r in rows] == [5, 4, 3]
        assert all(len(r["ids"]) <= 2 for r in rows)
        assert [len(r["ids"]) for r in rows] == [2, 2, 1]
        assert inv["facts"]["sampled"] == 5
        d = build_payload(inv, generated_at=1.0)
        assert d["tiers"][0]["count"] == 12
        assert d["tiers"][0]["shown"] == 5
        assert d["sampling"]["facts_shown"] == 5
        assert sum(1 for p in d["points"] if p[3] == 0) == 5

    def test_satellite_cap_limits_points_but_keeps_total_counts(self):
        inv = inventory(
            facts={
                "total": 200,
                "sampled": 200,
                "by_user": [
                    {
                        "key": "u1",
                        "count": 200,
                        "ids": list(range(1, 41)),
                    }
                ],
            },
            users={
                "total": 1,
                "by_user": [
                    {
                        "key": "u1",
                        "token": "abcdef0123456789",
                        "facts": 200,
                        "sessions": 0,
                        "messages": 0,
                        "chat_count": 0,
                        "has_persona": False,
                        "has_growth": False,
                    }
                ],
            },
        )
        d = build_payload(inv, generated_at=1.0)
        fact_points = [p for p in d["points"] if p[3] == 0]
        assert len(fact_points) == 5
        assert next(t for t in d["tiers"] if t["key"] == "facts")["count"] == 200
        assert d["sampling"]["facts_shown"] == 5
        assert d["sampling"]["facts_per_user_limit"] == 40

    @pytest.mark.asyncio
    async def test_user_memory_inventory_and_detail(self):
        store = InMemoryMemoryStore()
        sid = await store.resolve_session("u1", None)
        await store.append_message(sid, "user", "hello", None, None)
        await store.save_fact("u1", "住在北京", [0.1], session_id=sid)
        await store.set_user_persona("u1", "猫娘")
        await store.set_persona_growth("u1", "关系逐渐亲近")
        await store.bump_chat_count("u1")
        inv = await store.nebula_inventory(per_source_limit=2, max_chunks=10)
        inv_text = json.dumps(inv, ensure_ascii=False)
        assert "猫娘" not in inv_text and "关系逐渐" not in inv_text
        row = inv["users"]["by_user"][0]
        assert row["key"] == "u1" and len(row["token"]) == 16
        assert row["token"] != "u1" and "u1" not in row["token"]
        assert row["has_persona"] is True and row["has_growth"] is True
        assert (row["facts"], row["sessions"], row["messages"], row["chat_count"]) == (
            1,
            1,
            1,
            1,
        )
        detail = await store.nebula_item("user", row["token"])
        assert detail["kind"] == "user" and detail["id"] == row["token"]
        assert detail["persona"] == "猫娘"
        assert detail["persona_growth"] == "关系逐渐亲近"
        assert (
            detail["facts"] == 1
            and detail["sessions"] == 1
            and detail["chat_count"] == 1
        )
        short = await store.nebula_item("user", row["token"], text_limit=2)
        assert short["persona"] == "猫娘"[:2]
        assert short["persona_growth"] == "关系逐渐亲近"[:2]
        assert await store.nebula_item("user", "not-a-token") is None
        assert await store.nebula_item("fact", "not-an-int") is None

    @pytest.mark.asyncio
    async def test_user_core_limit_does_not_hide_user_detail(self):
        """L5：未上屏核心星的详情仍可读，Top N 不是数据删除。"""
        store = InMemoryMemoryStore()
        for i in range(5):
            await store.bump_chat_count(f"u{i}")
        inv = await store.nebula_inventory()
        d = build_payload(inv, generated_at=1.0, user_core_limit=2)
        assert d["db"]["users"] == 5
        last = inv["users"]["by_user"][-1]
        detail = await store.nebula_item("user", last["token"])
        assert detail is not None and detail["user_id"] == last["key"]
        assert detail["chat_count"] == 1

    @pytest.mark.asyncio
    async def test_layout_from_memory_store_keeps_all_sources(self):
        store = InMemoryMemoryStore()
        for i in range(5):
            await store.kb_add_source(f"源{i}", "text")
            await store.kb_add_chunks(str(i + 1), [f"c{j}" for j in range(4)], [[]] * 4)
        inv = await store.nebula_inventory(per_source_limit=1, max_chunks=3)
        d = build_payload(inv, generated_at=1.0)
        kb_clusters = [c for c in d["clusters"] if c["tier"] == 1]
        assert len(kb_clusters) == 3, "预算 3 时只上线 3 个源（每源 1 个点）"
        assert all(c["shown"] == 1 for c in kb_clusters)
        assert math.isclose(sum(c["shown"] for c in kb_clusters), 3)
