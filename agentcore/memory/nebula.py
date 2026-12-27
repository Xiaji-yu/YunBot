"""记忆星云：把只读聚合**布局成 3D 坐标**（B 方案：结构化分簇）。

设计边界（第一版刻意做的取舍）：

- **不用 embedding**：短期记忆没有向量列，且 1024 维投影只保留约 26% 的
  近邻结构（2026-11-02 对生产库实测），画出来会让"邻近"看起来比实际更确定。
  这一版只按「类型 → 子簇」摆放：各层各有天区，簇中心按斐波那契球冠分布，
  簇内点按哈希播种的高斯散布。语义投影留给 A 阶段做开关。
- **确定性**：所有位置只由 (tier, 簇 key, 序号) 派生，不掺时间/随机源——
  刷新前后同一批数据长在同一处，否则用户会以为记忆在漂移。
- **零正文**：本模块只接收计数与标识（``BaseMemoryStore.nebula_inventory``），
  不接触 content / embedding / group_id。

坐标统一落在 [-1, 1]，前端第一人称相机再映射到世界坐标做透视与视差。
"""

from __future__ import annotations

import hashlib
import math
import random
import time
from typing import Any

# tier, 中文名, 天区中心方向, 球冠张角, 半径
_TIERS = (
    ("facts", "长期事实", (-0.20, 0.50, 0.30), 1.25, 0.76),
    ("kb", "知识库", (-0.55, -0.18, -0.46), 0.98, 0.86),
    ("session", "会话", (0.35, -0.35, 0.30), 1.10, 0.74),
    ("user", "用户记忆", (-0.05, 0.12, 0.72), 1.05, 0.70),
)
_TIER_KB = 1
_TIER_SESSION = 2
_TIER_USER = 3
# points 里 tier=4 表示"会话时间轨道"上的点；它们的 clusterIndex 仍指向
# clusters 数组里对应的会话簇（tier=2），而不是另一个 tier=4 的簇。
_ORBIT = 4
# 用户核心星渲染预算：只限制上屏星体，聚合总数与 token 详情不受影响。
_USER_CORE_MAX = 512

# 每颗恒星最多渲染 5 颗卫星：再多就把行星系糊成一团，细节不可辨。
_MAX_SATELLITES = 5
# 会话轨道上限：再多也只是把同一个会话糊成一团光斑
_ORBIT_MAX = 18
_GOLDEN = 2.399963229728653


def _norm(v: tuple[float, float, float]) -> tuple[float, float, float]:
    m = math.sqrt(sum(x * x for x in v)) or 1.0
    return (v[0] / m, v[1] / m, v[2] / m)


def _cross(
    a: tuple[float, float, float], b: tuple[float, float, float]
) -> tuple[float, float, float]:
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _basis(d: tuple[float, float, float]):
    """以 d 为极轴的右手正交基（d 本身 + 两个切向）。"""
    d = _norm(d)
    ref = (0.0, 1.0, 0.0) if abs(d[1]) < 0.9 else (1.0, 0.0, 0.0)
    u = _norm(_cross(ref, d))
    v = _cross(d, u)
    return d, u, v


def _rng(*parts: str) -> random.Random:
    h = hashlib.blake2b("|".join(parts).encode("utf-8"), digest_size=8).digest()
    return random.Random(int.from_bytes(h, "big"))


def _short_hash(text: str, width: int = 8) -> str:
    """不可逆短标识：用户 QQ 号不能直接上图（web 面已经只出计数，别再放号）。"""
    h = hashlib.blake2b(text.encode("utf-8"), digest_size=8).hexdigest()
    return h[:width]


def _cluster_centers(count: int, tier: int):
    """球冠上的斐波那契分布：簇不重叠，且数量变化时只有末尾几个挪位。"""
    _, _, base_dir, spread, radius = _TIERS[tier]
    d, u, v = _basis(base_dir)
    out = []
    for i in range(count):
        t = (i + 0.5) / max(1, count)
        r = spread * math.sqrt(t)
        th = i * _GOLDEN
        p = (
            d[0] + r * (math.cos(th) * u[0] + math.sin(th) * v[0]),
            d[1] + r * (math.cos(th) * u[1] + math.sin(th) * v[1]),
            d[2] + r * (math.cos(th) * u[2] + math.sin(th) * v[2]),
        )
        p = _norm(p)
        out.append((p[0] * radius, p[1] * radius, p[2] * radius))
    return out


def _spread_of(total: int, spacing: float) -> float:
    """簇的视觉半径。

    上限取 ``0.34 * 簇间距``：不这么钳住，源多的层（71 个知识源）簇内散布会
    超过簇间距，整层糊成一团——「类型 → 子簇」的结构就看不见了（2026-11-02
    真实数据预览实测）。簇间距按本层半径、张角与簇数估算。
    """
    return min(
        0.34 * spacing,
        0.030 + 0.020 * math.log10(1 + max(0, total)),
    )


def _facts_clusters(inv: dict) -> list[dict]:
    rows = inv.get("facts", {}).get("by_user") or []
    return [
        {
            "key": f"u:{r['key']}",
            "label": "用户 #" + _short_hash(str(r["key"])),
            "size": int(r["count"]),
            "shown": len(r.get("ids") or []),
            "ids": [int(i) for i in (r.get("ids") or [])],
        }
        for r in rows
    ]


def _kb_clusters(inv: dict) -> list[dict]:
    rows = inv.get("kb", {}).get("by_source") or []
    return [
        {
            "key": f"k:{r['source_id']}",
            "label": "源 #" + str(r["source_id"]),
            "size": int(r["count"]),
            "shown": len(r.get("ids") or []),
            "ids": [int(i) for i in (r.get("ids") or [])],
        }
        for r in rows
    ]


def _session_clusters(inv: dict) -> list[dict]:
    rows = inv.get("sessions", {}).get("by_session") or []
    return [
        {
            "key": f"s:{r['id']}",
            "label": "会话 #" + str(r["id"]),
            "size": int(r["messages"]),
            "shown": min(int(r["messages"]), _ORBIT_MAX),
            "ids": [],
            "id": int(r["id"]) if str(r["id"]).isdigit() else 0,
            "scope": str(r.get("scope") or "private"),
        }
        for r in rows
    ]


def _user_clusters(inv: dict, limit: int) -> list[dict]:
    """确定性 Top N 用户核心：复用 facts 簇 key 锚定，不截断聚合总数。"""
    rows = inv.get("users", {}).get("by_user") or []
    # 不依赖存储返回顺序：记忆量降序，同量按 key 升序。
    rows = sorted(
        rows,
        key=lambda r: (
            -(
                int(r.get("facts") or 0)
                + int(r.get("sessions") or 0)
                + int(r.get("chat_count") or 0)
            ),
            str(r["key"]),
        ),
    )[: max(0, int(limit))]
    out = []
    for r in rows:
        core = max(
            1,
            int(r.get("facts") or 0)
            + int(r.get("sessions") or 0)
            + int(r.get("chat_count") or 0),
        )
        out.append(
            {
                "key": f"u:{r['key']}",
                "label": "用户 #" + _short_hash(str(r["key"])),
                "size": core,
                "shown": 1,
                "ids": [],
                "id": str(r.get("token") or ""),
            }
        )
    return out


def build_payload(
    inventory: dict,
    *,
    generated_at: float | None = None,
    cache_ttl: float = 60.0,
    per_source_limit: int = 40,
    max_chunks: int = 3000,
    user_core_limit: int = _USER_CORE_MAX,
) -> dict[str, Any]:
    """聚合结果 → 星云布局。纯函数（同输入必得同输出），无 IO。"""
    tier_clusters = [
        _facts_clusters(inventory),
        _kb_clusters(inventory),
        _session_clusters(inventory),
        _user_clusters(inventory, user_core_limit),
    ]
    centers = [_cluster_centers(len(c), i) for i, c in enumerate(tier_clusters)]
    # 用户记忆核心锚定在该用户 facts 簇中心；没有事实簇的用户回退到用户天区。
    fact_centers = {
        row["key"]: centers[0][idx] for idx, row in enumerate(tier_clusters[0])
    }
    fallback_user_centers = centers[_TIER_USER]
    centers[_TIER_USER] = [
        fact_centers.get(row["key"], fallback_user_centers[idx])
        for idx, row in enumerate(tier_clusters[_TIER_USER])
    ]

    def _orbit_points(
        cx: float,
        cy: float,
        cz: float,
        tier: int,
        cid: int,
        count: int,
        ids: list[int],
        rng: random.Random,
        *,
        per_ring: int,
        base_rad: float,
        ring_gap: float,
        z_ratio: float,
        item_id: int | None = None,
    ) -> None:
        """把成员放到绕簇核的同心椭圆轨道上（行星系的卫星环）。"""
        phase = rng.random() * math.tau
        tilt = (rng.random() - 0.5) * 0.7
        ca, sa = math.cos(tilt), math.sin(tilt)
        for i in range(count):
            ring = i // per_ring
            slot = i % per_ring
            th = phase + slot * (math.tau / per_ring) + ring * 0.55
            rad = base_rad + ring * ring_gap
            px, py = math.cos(th) * rad, math.sin(th) * rad * 0.64
            ox = px * ca - py * sa
            oy = px * sa + py * ca
            oz = math.sin(th * 1.7 + ring) * rad * z_ratio
            pid = (
                item_id if item_id is not None else (int(ids[i]) if i < len(ids) else 0)
            )
            # 点协议：[x, y, z, tier, clusterIndex, itemId]。clusterIndex 是
            # clusters 的全局下标；时间轨道点与所属会话恒星共用同一个
            # clusterIndex、tier=4 且 itemId 相同，因此客户端必须用坐标/序号
            # 区分同一会话的多颗轨道点，而不能只用 (tier, clusterIndex, id)。
            points.append([cx + ox, cy + oy, cz + oz, tier, cid, pid])

    clusters: list[dict] = []
    points: list[list] = []
    layer_points = [0, 0, 0, 0]
    for tier, rows in enumerate(tier_clusters):
        for idx, row in enumerate(rows):
            cx, cy, cz = centers[tier][idx]
            cid = len(clusters)
            sat_count = min(int(row["shown"]), _MAX_SATELLITES)
            clusters.append(
                {
                    "tier": tier,
                    "label": row["label"],
                    "size": row["size"],
                    "shown": row["shown"] if tier == _TIER_USER else sat_count,
                    "x": round(cx, 4),
                    "y": round(cy, 4),
                    "z": round(cz, 4),
                    **({"scope": row["scope"]} if "scope" in row else {}),
                }
            )
            rng = _rng(row["key"])
            ids = row.get("ids") or []
            if tier == _TIER_USER:
                # 用户记忆恒星：单颗星体，正好落在用户 facts 簇中心，不抖动。
                points.append([cx, cy, cz, tier, cid, str(row.get("id") or "")])
                layer_points[tier] += 1
                continue
            if tier == _TIER_SESSION:
                # 会话恒星放在星簇中心，卫星是绕它运行的时间轨道点（最多 5 颗）。
                sid = int(row.get("id") or 0)
                points.append([cx, cy, cz, tier, cid, sid])
                layer_points[tier] += 1
                _orbit_points(
                    cx,
                    cy,
                    cz,
                    _ORBIT,
                    cid,
                    sat_count,
                    ids,
                    rng,
                    per_ring=_MAX_SATELLITES,
                    base_rad=0.055,
                    ring_gap=0.018,
                    z_ratio=0.16,
                    item_id=sid,
                )
                continue
            # 长期事实/知识块：最多 5 颗卫星按同心轨道环绕簇核恒星。
            _orbit_points(
                cx,
                cy,
                cz,
                tier,
                cid,
                sat_count,
                ids,
                rng,
                per_ring=_MAX_SATELLITES,
                base_rad=0.048,
                ring_gap=0.015,
                z_ratio=0.18,
            )
            layer_points[tier] += sat_count

    # 统一缩放进 [-1, 1]：各层半径本来就按比例设好，这里只压掉高斯尾巴
    maxabs = max((abs(v) for p in points for v in p[:3]), default=0.0)
    if maxabs > 1.0:
        scale = 1.0 / maxabs
        for p in points:
            p[0] = round(p[0] * scale, 3)
            p[1] = round(p[1] * scale, 3)
            p[2] = round(p[2] * scale, 3)
        for c in clusters:
            c["x"] = round(c["x"] * scale, 4)
            c["y"] = round(c["y"] * scale, 4)
            c["z"] = round(c["z"] * scale, 4)
    else:
        for p in points:
            p[0] = round(p[0], 3)
            p[1] = round(p[1], 3)
            p[2] = round(p[2], 3)

    kb = inventory.get("kb", {})
    facts_inv = inventory.get("facts", {})
    users_inv = inventory.get("users", {})
    fact_shown = sum(c["shown"] for c in clusters if c["tier"] == 0)
    return {
        "generated_at": float(
            generated_at if generated_at is not None else time.time()
        ),
        "cache_ttl": float(cache_ttl),
        "tiers": [
            {
                "key": key,
                "label": label,
                "count": (
                    int(users_inv.get("total") or len(users_inv.get("by_user") or []))
                    if key == "user"
                    else sum(row["size"] for row in rows)
                ),
                "shown": layer_points[i],
                "clusters": len(rows),
            }
            for i, ((key, label, *_rest), rows) in enumerate(
                zip(_TIERS, tier_clusters, strict=True)
            )
        ],
        "clusters": clusters,
        "points": points,
        "sampling": {
            "per_source_limit": int(per_source_limit),
            "max_chunks": int(max_chunks),
            "shown": int(kb.get("sampled") or 0),
            "facts_per_user_limit": int(per_source_limit),
            "facts_max": int(max_chunks),
            "facts_shown": int(fact_shown or 0),
            "user_core_limit": max(0, int(user_core_limit)),
            "user_core_total": int(
                users_inv.get("total") or len(users_inv.get("by_user") or [])
            ),
            "user_core_shown": len(tier_clusters[_TIER_USER]),
        },
        "db": {
            "facts": int(facts_inv.get("total") or 0),
            "kb_chunks": int(kb.get("total") or 0),
            "kb_sources": int(kb.get("sources") or 0),
            "messages": int(inventory.get("messages", {}).get("total") or 0),
            "sessions": int(inventory.get("sessions", {}).get("total") or 0),
            "users": int(users_inv.get("total") or len(users_inv.get("by_user") or [])),
            "user_state": int(inventory.get("user_state") or 0),
            "group_persona": int(inventory.get("group_persona") or 0),
            "dim": int(inventory.get("dim") or 0),
        },
    }
