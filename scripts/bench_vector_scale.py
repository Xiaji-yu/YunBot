#!/usr/bin/env python
"""一次性规模基准：默认维度下 HNSW 与精确扫描的延迟/召回，以及超限列的退化成本。

    .venv/bin/python scripts/bench_vector_scale.py                    # 10k/50k 行 × 默认维度
    .venv/bin/python scripts/bench_vector_scale.py --rows 20000 --queries 100
    .venv/bin/python scripts/bench_vector_scale.py --over-limit-dims 2048
    .venv/bin/python scripts/bench_vector_scale.py --json /tmp/bench.json

DSN 依次取 ``--dsn``、环境变量 ``BENCH_DATABASE_URL``、``TEST_DATABASE_URL``。这是**一次性、
opt-in** 的基准，不进 CI：数字依赖机器与 pgvector 版本，只用来回答「默认配置 + 真实量级」
下 HNSW 快多少、召回多少、没有 ANN 索引时退化多少。

建议给基准单独一个空库（``BENCH_DATABASE_URL``）：``tests/test_pg_store.py`` 会在
``TEST_DATABASE_URL`` 指向的库里留下 ``public.facts``/``kb_chunks``，那是下面安全边界的
拒绝条件之一。

安全边界：所有对象都建在自建的 ``bench_<uuid8>`` schema 里，结束即 ``DROP SCHEMA CASCADE``
（``--keep`` 保留）。目标库 ``public`` 下已有 ``facts``/``kb_chunks``（真实 bot 库的特征）
直接拒绝；库名不含 test/bench/scratch/ctest、或端口是 5432（本机生产库端点）时也拒绝，
确认无误后加 ``--allow-non-test-db`` 覆盖。

向量数据由服务端 ``random()`` 生成，不读任何真实数据；查询向量在本地随机生成。
默认灌的是**有簇结构**的合成数据（``--clusters 50`` 个质心 + ``--noise 0.1`` 噪声，
查询向量取「质心 + 噪声」），这样 recall 才有参考意义。``--clusters 0`` 是纯随机向量：
1024 维均匀随机向量两两近乎正交、没有簇结构，是 ANN 的最坏情况，recall 会塌到接近 0，
只适合看延迟。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import re
import sys
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import asyncpg  # noqa: E402

from agentcore.embedding.client import DEFAULT_DIM  # noqa: E402

HNSW_MAX_VECTOR_DIM = 2000  # pgvector hnsw/ivfflat 对 vector 列的维度上限
_MEM_RE = re.compile(r"^\d+(kB|MB|GB)$")


def _parse_rows(raw: str) -> list[int]:
    rows: list[int] = []
    for part in raw.split(","):
        part = part.strip()
        if not part:
            continue
        value = int(part)
        if value <= 0:
            raise SystemExit(f"--rows 需要正整数，收到 {part!r}")
        rows.append(value)
    if not rows:
        raise SystemExit("--rows 不能为空")
    return rows


def _positive_int(raw: str) -> int:
    value = int(raw)
    if value <= 0:
        raise argparse.ArgumentTypeError("需要正整数")
    return value


def _percentile(ordered: list[float], q: float) -> float:
    if not ordered:
        return float("nan")
    return ordered[min(len(ordered) - 1, int(len(ordered) * q))]


def _stats(samples_ms: list[float]) -> dict[str, float]:
    ordered = sorted(samples_ms)
    return {
        "p50_ms": round(_percentile(ordered, 0.5), 3),
        "p95_ms": round(_percentile(ordered, 0.95), 3),
        "mean_ms": round(sum(ordered) / len(ordered), 3),
        "min_ms": round(ordered[0], 3),
        "max_ms": round(ordered[-1], 3),
    }


def _vector_text(values: list[float]) -> str:
    return "[" + ",".join(f"{value:.6f}" for value in values) + "]"


def _vector_literal(dims: int) -> str:
    return _vector_text([random.random() for _ in range(dims)])


def _make_centroids(clusters: int, dims: int) -> list[list[float]]:
    return [[random.random() * 2 - 1 for _ in range(dims)] for _ in range(clusters)]


def _query_vectors(
    dims: int, queries: int, centroids: list[list[float]], noise: float
) -> list[str]:
    """查询向量：有簇数据时取「质心 + 噪声」，纯随机时直接随机。"""
    if not centroids:
        return [_vector_literal(dims) for _ in range(queries)]
    vectors: list[str] = []
    for _ in range(queries):
        centre = random.choice(centroids)
        vectors.append(
            _vector_text([value + random.uniform(-noise, noise) for value in centre])
        )
    return vectors


def _dsn_port(dsn: str) -> int:
    """DSN 里客户端连的端口；没写就按 5432 算（默认端点按生产库对待）。"""
    if "://" in dsn:
        return urlparse(dsn).port or 5432
    match = re.search(r"(?:^|\s)port=(\d+)", dsn)
    return int(match.group(1)) if match else 5432


async def _guard(
    conn: asyncpg.Connection, *, client_port: int, allow_non_test_db: bool
) -> None:
    hits = await conn.fetchval(
        "select count(*) from pg_class c "
        "join pg_namespace n on n.oid = c.relnamespace "
        "where n.nspname = 'public' and c.relname in ('facts', 'kb_chunks')"
    )
    if hits:
        raise SystemExit(
            "拒绝执行：目标库 public 下已有 facts/kb_chunks，看起来是真实 bot 库。"
            "请指向独立的 scratch/测试库。"
        )
    if allow_non_test_db:
        return
    dbname = (await conn.fetchval("select current_database()")) or ""
    tokens = ("test", "bench", "scratch", "ctest")
    if not any(token in dbname.lower() for token in tokens):
        raise SystemExit(
            f"拒绝执行：库名 {dbname!r} 不含 {'/'.join(tokens)}。"
            "确认是独立测试库后加 --allow-non-test-db。"
        )
    if client_port == 5432:
        raise SystemExit(
            f"拒绝执行：DSN 端口 {client_port} 是本机生产库端点。"
            "确认是独立测试库后加 --allow-non-test-db。"
        )


async def _fill(
    conn: asyncpg.Connection,
    table: str,
    rows: int,
    dims: int,
    *,
    clusters: int = 0,
    noise: float = 0.0,
) -> tuple[float, list[list[float]]]:
    """建表 + 服务端灌数 + ANALYZE，返回 (耗时秒数, 质心向量)。

    ``clusters > 0`` 时每行是「某个质心 + 噪声」：质心在本地随机生成、写进临时质心
    表（灌完即删），噪声由服务端 ``random()`` 逐维生成。``clusters == 0`` 是纯随机
    向量（ANN 最坏情况）。
    """
    await conn.execute(
        f"CREATE TABLE {table} (id bigint primary key, embedding vector({dims}))"
    )
    centroids: list[list[float]] = []
    started = time.perf_counter()
    if clusters > 0:
        centroids = _make_centroids(clusters, dims)
        centroid_table = f"{table}_centroids"
        await conn.execute(
            f"CREATE TABLE {centroid_table} "
            f"(id int primary key, embedding vector({dims}))"
        )
        await conn.executemany(
            f"INSERT INTO {centroid_table} (id, embedding) VALUES ($1, $2::vector)",
            [(idx, _vector_text(vec)) for idx, vec in enumerate(centroids)],
        )
        await conn.execute(
            f"INSERT INTO {table} (id, embedding) "
            f"SELECT g, c.embedding + ARRAY(SELECT (random() - 0.5) * $1::float8 "
            f"* CASE WHEN g > 0 THEN 1 ELSE 1 END "
            f"FROM generate_series(1, {dims}))::real[]::vector "
            f"FROM generate_series(1, {rows}) g "
            f"JOIN {centroid_table} c ON c.id = (g % {clusters})",
            2 * noise,
        )
        await conn.execute(f"DROP TABLE {centroid_table}")
    else:
        await conn.execute(
            f"INSERT INTO {table} (id, embedding) "
            f"SELECT g, ARRAY(SELECT (random() * 2 - 1) "
            f"* CASE WHEN g > 0 THEN 1 ELSE 1 END "
            f"FROM generate_series(1, {dims}))::real[]::vector "
            f"FROM generate_series(1, {rows}) g"
        )
    # 噪声子查询必须与外层 g 相关，否则 PG 当成 InitPlan 只算一次、每行拿到同一个噪声，
    # 表里会出现成批完全相同的向量（ANN 与精确 top-k 各自任取并列行，recall 失真）。
    sample = min(5, rows)
    distinct = await conn.fetchval(
        f"SELECT count(DISTINCT embedding) FROM "
        f"(SELECT embedding FROM {table} LIMIT {sample}) s"
    )
    if distinct < sample:
        raise SystemExit(
            f"拒绝继续：{table} 抽样 {sample} 行只有 {distinct} 个不同向量，"
            "服务端噪声被复用，基准结果无意义。"
        )
    await conn.execute(f"ANALYZE {table}")
    return time.perf_counter() - started, centroids


async def _build_hnsw(
    conn: asyncpg.Connection, table: str, maintenance_work_mem: str
) -> tuple[float, str | None]:
    """建 HNSW 索引；失败时返回 (耗时, 错误文本)，事务回滚后连接仍可用。"""
    sql = (
        f"CREATE INDEX {table}_embedding_idx ON {table} "
        "USING hnsw (embedding vector_cosine_ops)"
    )
    started = time.perf_counter()
    try:
        async with conn.transaction():
            await conn.execute(
                f"SET LOCAL maintenance_work_mem = '{maintenance_work_mem}'"
            )
            await conn.execute(sql)
    except asyncpg.PostgresError as exc:
        return time.perf_counter() - started, f"{type(exc).__name__}: {exc}"
    return time.perf_counter() - started, None


def _check_plan(plan: str, *, ann: bool) -> None:
    """测量前核对实际扫描方式：ANN 必须走索引，精确阶段必须走顺序扫描。"""
    if ann and "Index Scan" not in plan:
        raise SystemExit(f"ANN 阶段没有用到 HNSW 索引（plan={plan!r}），测量无效")
    if not ann and ("Seq Scan" not in plan or "Index" in plan):
        raise SystemExit(f"精确阶段仍在走索引（plan={plan!r}），测量无效")


async def _run_queries(
    conn: asyncpg.Connection,
    table: str,
    vectors: list[str],
    top_k: int,
    *,
    ann: bool,
    ef_search: int,
    warmup: int = 0,
) -> tuple[list[float], list[list[int]], dict[str, object]]:
    """跑一遍 top-k 查询，返回 (每条耗时 ms, 每条结果 id, 计划与服务端耗时)。

    两个阶段的 SQL 文本不同（带 ``/* bench:ann */`` / ``/* bench:exact */`` 标记）：
    PostgreSQL 的预编译计划缓存按语句文本复用计划，``enable_indexscan=off`` 不会让
    已缓存的索引计划失效，文本相同的话「精确」阶段会悄悄继续走 HNSW。
    先跑 ``warmup`` 条不计时，避开刚灌完数的冷缓存。
    """
    marker = "ann" if ann else "exact"
    sql = (
        f"SELECT id FROM {table} ORDER BY embedding <=> $1::vector "
        f"LIMIT {top_k} /* bench:{marker} */"
    )
    if ann:
        await conn.execute(f"SET hnsw.ef_search = {int(ef_search)}")
    else:
        await conn.execute("SET enable_indexscan = off")
        await conn.execute("SET enable_indexonlyscan = off")
        await conn.execute("SET enable_bitmapscan = off")
    latencies: list[float] = []
    ids: list[list[int]] = []
    info: dict[str, object] = {"plan": "", "server_ms": None}
    try:
        rows = await conn.fetch(f"EXPLAIN (ANALYZE, COSTS OFF) {sql}", vectors[0])
        lines = [row[0].strip() for row in rows]
        plan = next((line for line in lines if "Scan" in line), "")
        _check_plan(plan, ann=ann)
        server_ms: float | None = None
        for line in lines:
            if line.startswith("Execution Time:"):
                server_ms = float(line.split(":", 1)[1].replace("ms", "").strip())
        info = {"plan": plan, "server_ms": server_ms}
        for _ in range(warmup):
            await conn.fetch(sql, vectors[0])
        for vector in vectors:
            started = time.perf_counter()
            fetched = await conn.fetch(sql, vector)
            latencies.append((time.perf_counter() - started) * 1000)
            ids.append([row["id"] for row in fetched])
    finally:
        if ann:
            await conn.execute("RESET hnsw.ef_search")
        else:
            await conn.execute("RESET enable_indexscan")
            await conn.execute("RESET enable_indexonlyscan")
            await conn.execute("RESET enable_bitmapscan")
    return latencies, ids, info


async def _measure_scale(
    conn: asyncpg.Connection,
    *,
    rows: int,
    dims: int,
    queries: int,
    top_k: int,
    ef_search: int,
    maintenance_work_mem: str,
    warmup: int = 0,
    clusters: int = 0,
    noise: float = 0.0,
) -> dict[str, object]:
    table = f"bench_vec_{dims}_{rows}"
    fill_s, centroids = await _fill(
        conn, table, rows, dims, clusters=clusters, noise=noise
    )
    table_bytes = int(
        await conn.fetchval("select pg_total_relation_size($1::regclass)", table)
    )
    build_s, build_error = await _build_hnsw(conn, table, maintenance_work_mem)
    index_bytes = 0
    if build_error is None:
        index_bytes = int(
            await conn.fetchval(
                "select pg_relation_size($1::regclass)", f"{table}_embedding_idx"
            )
        )
    vectors = _query_vectors(dims, queries, centroids, noise)
    ann_ms: list[float] = []
    ann_ids: list[list[int]] = []
    ann_info: dict[str, object] = {}
    if build_error is None:
        ann_ms, ann_ids, ann_info = await _run_queries(
            conn, table, vectors, top_k, ann=True, ef_search=ef_search, warmup=warmup
        )
    exact_ms, exact_ids, exact_info = await _run_queries(
        conn, table, vectors, top_k, ann=False, ef_search=ef_search, warmup=warmup
    )
    recall = None
    if ann_ids:
        hits = sum(
            len(set(a) & set(e)) for a, e in zip(ann_ids, exact_ids, strict=True)
        )
        recall = round(hits / (len(ann_ids) * top_k), 4)
    return {
        "kind": "in_limit",
        "dims": dims,
        "rows": rows,
        "clusters": clusters,
        "noise": noise,
        "fill_seconds": round(fill_s, 3),
        "index_build_seconds": round(build_s, 3),
        "index_build_error": build_error,
        "table_bytes": table_bytes,
        "index_bytes": index_bytes,
        "ann": {**_stats(ann_ms), **ann_info} if ann_ms else None,
        "exact": {**_stats(exact_ms), **exact_info},
        f"recall_at_{top_k}": recall,
    }


async def _measure_over_limit(
    conn: asyncpg.Connection,
    *,
    rows: int,
    dims: int,
    queries: int,
    top_k: int,
    maintenance_work_mem: str,
    warmup: int = 0,
    clusters: int = 0,
    noise: float = 0.0,
) -> dict[str, object]:
    table = f"bench_vec_{dims}_{rows}"
    fill_s, centroids = await _fill(
        conn, table, rows, dims, clusters=clusters, noise=noise
    )
    table_bytes = int(
        await conn.fetchval("select pg_total_relation_size($1::regclass)", table)
    )
    build_s, build_error = await _build_hnsw(conn, table, maintenance_work_mem)
    vectors = _query_vectors(dims, queries, centroids, noise)
    exact_ms, _ids, exact_info = await _run_queries(
        conn, table, vectors, top_k, ann=False, ef_search=0, warmup=warmup
    )
    return {
        "kind": "over_limit",
        "dims": dims,
        "rows": rows,
        "clusters": clusters,
        "noise": noise,
        "fill_seconds": round(fill_s, 3),
        "index_build_seconds": round(build_s, 3),
        "index_build_error": build_error,
        "table_bytes": table_bytes,
        "index_bytes": 0,
        "ann": None,
        "exact": {**_stats(exact_ms), **exact_info},
    }


def _mb(num_bytes: int) -> float:
    return round(num_bytes / (1024 * 1024), 2)


def _print_scale(result: dict[str, object], top_k: int) -> None:
    dims = result["dims"]
    rows = result["rows"]
    print(
        f"[bench] dims={dims} rows={rows} fill={result['fill_seconds']}s "
        f"table={_mb(int(result['table_bytes']))}MB",
        flush=True,
    )
    if result["index_build_error"]:
        print(
            f"        HNSW 建不出来（{result['index_build_seconds']}s）："
            f"{result['index_build_error']}",
            flush=True,
        )
    else:
        print(
            f"        HNSW 建索引 {result['index_build_seconds']}s "
            f"索引 {_mb(int(result['index_bytes']))}MB",
            flush=True,
        )
    ann = result["ann"]
    if ann:
        print(
            f"        ANN   p50={ann['p50_ms']}ms p95={ann['p95_ms']}ms "
            f"mean={ann['mean_ms']}ms server={ann['server_ms']}ms  plan={ann['plan']}",
            flush=True,
        )
    exact = result["exact"]
    print(
        f"        exact p50={exact['p50_ms']}ms p95={exact['p95_ms']}ms "
        f"mean={exact['mean_ms']}ms server={exact['server_ms']}ms  "
        f"plan={exact['plan']}",
        flush=True,
    )
    recall = result.get(f"recall_at_{top_k}")
    if recall is not None:
        print(f"        recall@{top_k}={recall}", flush=True)


def _print_summary(results: list[dict[str, object]], top_k: int) -> None:
    print("", flush=True)
    header = (
        f"{'dims':>5} {'rows':>8} {'ANN p50':>9} {'ANN p95':>9} "
        f"{'exact p50':>10} {'exact p95':>10} {'recall':>7} {'idx MB':>8} {'build s':>8}"
    )
    print(header, flush=True)
    print("-" * len(header), flush=True)
    for item in results:
        ann = item["ann"]
        exact = item["exact"]
        recall = item.get(f"recall_at_{top_k}")
        print(
            f"{item['dims']:>5} {item['rows']:>8} "
            f"{(str(ann['p50_ms']) if ann else '-'):>9} "
            f"{(str(ann['p95_ms']) if ann else '-'):>9} "
            f"{exact['p50_ms']:>10} {exact['p95_ms']:>10} "
            f"{(str(recall) if recall is not None else '-'):>7} "
            f"{_mb(int(item['index_bytes'])):>8} "
            f"{item['index_build_seconds']:>8}",
            flush=True,
        )


def _parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--dsn",
        default="",
        help="测试库 DSN；默认取 BENCH_DATABASE_URL/TEST_DATABASE_URL",
    )
    parser.add_argument(
        "--rows", default="10000,50000", help="逗号分隔的行数列表（默认 10000,50000）"
    )
    parser.add_argument(
        "--dims",
        type=_positive_int,
        default=DEFAULT_DIM,
        help="向量维度（默认取代码默认）",
    )
    parser.add_argument(
        "--clusters",
        type=int,
        default=50,
        help=(
            "合成数据的质心个数（默认 50）；0 表示纯随机向量"
            "（ANN 最坏情况，recall 无参考意义）"
        ),
    )
    parser.add_argument(
        "--noise",
        type=float,
        default=0.1,
        help="簇内噪声幅度（默认 0.1）：每行/每条查询向量 = 质心 ± noise",
    )
    parser.add_argument(
        "--queries", type=_positive_int, default=200, help="每档查询条数"
    )
    parser.add_argument(
        "--warmup",
        type=_positive_int,
        default=5,
        help="每个阶段计时前先跑几条不计时（默认 5），避开冷缓存",
    )
    parser.add_argument("--top-k", type=_positive_int, default=10, help="top-k")
    parser.add_argument(
        "--ef-search", type=_positive_int, default=40, help="hnsw.ef_search（默认 40）"
    )
    parser.add_argument(
        "--maintenance-work-mem",
        default="512MB",
        help="建索引时的 maintenance_work_mem（默认 512MB；行数×维度×4B 需能装进图）",
    )
    parser.add_argument(
        "--over-limit-dims",
        type=int,
        default=0,
        help="额外测一档超过 2000 维的列（默认不测；如 2048），只跑精确扫描",
    )
    parser.add_argument(
        "--over-limit-rows",
        type=int,
        default=0,
        help="超限档的行数；默认取 --rows 里最小的一档，便于同规模对比",
    )
    parser.add_argument("--json", default="", help="把结果写成 JSON 文件")
    parser.add_argument("--keep", action="store_true", help="保留 bench_ schema")
    parser.add_argument(
        "--allow-non-test-db",
        action="store_true",
        help="库名/端口不符合测试库特征时仍执行（已确认是独立库再用）",
    )
    args = parser.parse_args(argv)
    if not _MEM_RE.match(args.maintenance_work_mem):
        parser.error("--maintenance-work-mem 形如 512MB / 2GB")
    if args.over_limit_dims and args.over_limit_dims <= HNSW_MAX_VECTOR_DIM:
        parser.error(f"--over-limit-dims 必须 > {HNSW_MAX_VECTOR_DIM}")
    if args.over_limit_rows < 0:
        parser.error("--over-limit-rows 不能为负")
    if args.clusters < 0:
        parser.error("--clusters 不能为负")
    if args.noise < 0:
        parser.error("--noise 不能为负")
    return args


async def _amain(args: argparse.Namespace) -> int:
    dsn = (
        args.dsn
        or os.getenv("BENCH_DATABASE_URL")
        or os.getenv("TEST_DATABASE_URL")
        or ""
    ).strip()
    if not dsn:
        raise SystemExit(
            "需要 --dsn 或环境变量 BENCH_DATABASE_URL / TEST_DATABASE_URL（独立测试库）"
        )
    rows_list = _parse_rows(args.rows)
    over_limit_rows = args.over_limit_rows or min(rows_list)
    schema = f"bench_{uuid.uuid4().hex[:8]}"
    created = False
    results: list[dict[str, object]] = []
    conn = await asyncpg.connect(dsn)
    try:
        await _guard(
            conn,
            client_port=_dsn_port(dsn),
            allow_non_test_db=args.allow_non_test_db,
        )
        server = str(await conn.fetchval("select version()"))
        pgvector = await conn.fetchval(
            "select extversion from pg_extension where extname = 'vector'"
        )
        if not pgvector:
            raise SystemExit("目标库没有 vector 扩展，无法基准")
        print(f"[bench] schema={schema}", flush=True)
        print(f"[bench] {server.split(' on ')[0]} / pgvector {pgvector}", flush=True)
        if args.clusters > 0:
            print(
                f"[bench] 数据：{args.clusters} 个质心 + 噪声 ±{args.noise}"
                "（查询向量 = 质心 + 噪声）",
                flush=True,
            )
        else:
            print(
                "[bench] 数据：纯随机向量（ANN 最坏情况，recall 无参考意义）",
                flush=True,
            )
        await conn.execute(f'CREATE SCHEMA "{schema}"')
        created = True
        await conn.execute(f'SET search_path TO "{schema}", public')
        if args.dims > HNSW_MAX_VECTOR_DIM:
            print(
                f"[bench] 注意：--dims {args.dims} 超过 {HNSW_MAX_VECTOR_DIM}，"
                "HNSW 阶段预计失败，只能量精确扫描",
                flush=True,
            )
        for rows in rows_list:
            result = await _measure_scale(
                conn,
                rows=rows,
                dims=args.dims,
                queries=args.queries,
                top_k=args.top_k,
                ef_search=args.ef_search,
                maintenance_work_mem=args.maintenance_work_mem,
                warmup=args.warmup,
                clusters=args.clusters,
                noise=args.noise,
            )
            results.append(result)
            _print_scale(result, args.top_k)
        if args.over_limit_dims:
            result = await _measure_over_limit(
                conn,
                rows=over_limit_rows,
                dims=args.over_limit_dims,
                queries=args.queries,
                top_k=args.top_k,
                maintenance_work_mem=args.maintenance_work_mem,
                warmup=args.warmup,
                clusters=args.clusters,
                noise=args.noise,
            )
            results.append(result)
            _print_scale(result, args.top_k)
    finally:
        if created and not args.keep:
            await conn.execute(f'DROP SCHEMA IF EXISTS "{schema}" CASCADE')
        elif created:
            print(f"[bench] 保留 schema {schema}", flush=True)
        await conn.close()

    _print_summary(results, args.top_k)
    if args.json:
        payload = {
            "server": server,
            "pgvector": pgvector,
            "top_k": args.top_k,
            "queries": args.queries,
            "ef_search": args.ef_search,
            "maintenance_work_mem": args.maintenance_work_mem,
            "clusters": args.clusters,
            "noise": args.noise,
            "results": results,
        }
        Path(args.json).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        print(f"[bench] JSON 已写入 {args.json}", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(_amain(_parse_args(argv)))


if __name__ == "__main__":
    raise SystemExit(main())
