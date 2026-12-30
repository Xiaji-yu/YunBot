"""H4 迁移器测试：注册表/校验和/版本守卫/事务/锁/修复 + 备份表清单。

非 PG 用例默认套件即跑；PG 用例在 ``TEST_DATABASE_URL`` 下运行（CI 的 pgvector
service）。PG 用例使用**独立 schema**（search_path）而不是 TRUNCATE public，
避免与其他 PG 套件互相干扰；schema 名由 uuid 生成，不使用任何外部输入拼 DDL。
"""

import logging
import os
import re
import uuid
from pathlib import Path

import asyncpg
import pytest
import pytest_asyncio

from agentcore.embedding.client import DEFAULT_DIM
from agentcore.memory.migrate import (
    MIGRATION_LOCK_KEY,
    ChecksumMismatchError,
    DestructiveMigrationRequired,
    MigrationError,
    MigrationLockTimeout,
    SchemaTooNewError,
    checksum_of,
    migrate,
    migration_status,
)
from agentcore.memory.migrations import (
    MIGRATIONS,
    Migration,
    latest_version,
    validate_registry,
)
from agentcore.memory.schema import (
    CONFLICT_TARGET,
    DATA_TABLES,
    NON_DATA_TABLES,
    RESTORE_ORDER,
    STATS_TABLES,
)
from agentcore.memory.schema_repair import repair_schema

PG_URL = (os.getenv("TEST_DATABASE_URL") or "").strip()
_PG_MARK = pytest.mark.skipif(
    not PG_URL, reason="TEST_DATABASE_URL not set; PG migration tests skipped"
)

BASELINE = MIGRATIONS[0]


# ---------------------------------------------------------------------------
# 注册表与纯函数（无数据库）


def test_production_registry_is_valid():
    validate_registry()
    assert [m.version for m in MIGRATIONS] == [
        f"{i:04d}" for i in range(1, len(MIGRATIONS) + 1)
    ]
    assert latest_version() == MIGRATIONS[-1].version


def _write_migration(directory: Path, version: str, name: str, sql: str) -> Migration:
    path = directory / f"{version}_{name}.sql"
    path.write_text(sql, encoding="utf-8")
    return Migration(version=version, name=name, path=path)


def test_registry_rejects_unregistered_sql_file(tmp_path):
    registered = _write_migration(tmp_path, "0001", "one", "SELECT 1;")
    _write_migration(tmp_path, "0002", "two", "SELECT 2;")
    with pytest.raises(ValueError, match="unregistered"):
        validate_registry((registered,), directory=tmp_path)


def test_registry_rejects_gap_and_duplicate(tmp_path):
    one = _write_migration(tmp_path, "0001", "one", "SELECT 1;")
    three = _write_migration(tmp_path, "0003", "three", "SELECT 3;")
    with pytest.raises(ValueError, match="contiguous"):
        validate_registry((one, three), directory=None)
    two = _write_migration(tmp_path, "0001", "dup", "SELECT 2;")
    with pytest.raises(ValueError, match="duplicate"):
        validate_registry((one, two), directory=None)


def test_checksum_normalizes_newlines_only():
    assert checksum_of("SELECT 1;\n") == checksum_of("SELECT 1;\r\n")
    assert checksum_of("SELECT 1;") != checksum_of("SELECT 2;")


def test_backup_table_registry_includes_group_persona():
    assert "group_persona" in DATA_TABLES
    assert "group_persona" in RESTORE_ORDER
    assert CONFLICT_TARGET["group_persona"] == "group_id"
    assert "schema_migrations" in NON_DATA_TABLES
    assert "schema_migrations" not in DATA_TABLES


def test_stats_tables_match_embedded_ddl():
    """M7（REVIEW-ee39c8e..e55cab5）：stats 四表仍是内嵌自建（AGENTS §4 的登记
    例外），至少锁住「内嵌 DDL 实际建的表 == STATS_TABLES」——新增表忘登记会
    让备份/恢复与"所有表都要有归属"的检查静默漏掉它。"""
    from agentcore.groupstats import raw as raw_archive
    from agentcore.groupstats import store as stats_store

    pattern = re.compile(r"CREATE TABLE IF NOT EXISTS\s+(\w+)", re.IGNORECASE)
    declared = set(pattern.findall(stats_store.DDL)) | set(
        pattern.findall(raw_archive.DDL)
    )
    assert declared == set(STATS_TABLES)
    assert set(STATS_TABLES).isdisjoint(set(DATA_TABLES) | set(NON_DATA_TABLES))


def test_pg_dump_excludes_schema_migrations():
    from agentcore.backup import db_backup

    args = db_backup._pg_dump_rest_args(
        {"host": "h", "port": 5432, "user": "u", "database": "db"}
    )
    assert "--exclude-table=schema_migrations" in args
    # I2（REVIEW 2026-11-02）：统计四表同样排除（"不在备份范围"，JSONL 路径
    # 只遍历 DATA_TABLES，pg_dump 路径曾全量导出 → 产物不可互换 + NAS 吃满磁盘）
    for t in STATS_TABLES:
        assert f"--exclude-table={t}" in args, f"pg_dump 未排除统计表 {t}"
    assert args[-1] == "db", "数据库名必须是最后一个操作数"


# ---------------------------------------------------------------------------
# H1（REVIEW-ee39c8e..e55cab5）：执行期异常必须归入 MigrationError


class _FakeTransaction:
    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False


class _FakeConn:
    """最小 asyncpg 连接替身：只在 ``fail_on`` 命中的 SQL 上爆炸。"""

    def __init__(self, *, fail_on: str | None = None):
        self.fail_on = fail_on
        self.executed: list[str] = []

    async def fetchval(self, sql, *args):
        if "pg_try_advisory_lock" in sql:
            return True
        if "SUM(n - 1)" in sql:
            return 0
        return None

    async def fetch(self, sql, *args):
        return []

    async def fetchrow(self, sql, *args):
        # 只让 facts 的维度不一致，kb_chunks 保持对齐，避免重复触发
        return {"t": "vector(4)" if args and args[0] == "facts" else "vector(8)"}

    def transaction(self):
        return _FakeTransaction()

    async def execute(self, sql, *args):
        self.executed.append(sql)
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("DDL typo failed")


class _FakePool:
    def __init__(self, conn):
        self.conn = conn
        self.closed = False

    def acquire(self):
        pool = self

        class _Acquire:
            async def __aenter__(self):
                return pool.conn

            async def __aexit__(self, *exc):
                return False

        return _Acquire()

    async def close(self):
        self.closed = True


@pytest.mark.asyncio
async def test_migration_sql_error_is_wrapped_as_migration_error():
    """DDL 语法/权限错误原本以裸 RuntimeError 抛出 → 启动路径降级内存。

    回归断言：``migrate`` 必须抛 ``MigrationError`` 且保留原始异常链。
    """
    pool = _FakePool(_FakeConn(fail_on="CREATE EXTENSION IF NOT EXISTS vector"))
    with pytest.raises(MigrationError, match="migration failed") as excinfo:
        await migrate(pool, dim=8)
    assert isinstance(excinfo.value.__cause__, RuntimeError)
    assert "DDL typo failed" in str(excinfo.value.__cause__)


@pytest.mark.asyncio
async def test_repair_vector_sql_error_is_wrapped_as_migration_error():
    """vector 维度的 TRUNCATE/ALTER 报错同样不能被当成"普通故障"降级内存。"""
    pool = _FakePool(_FakeConn(fail_on="TRUNCATE TABLE facts"))
    with pytest.raises(MigrationError, match="schema repair failed") as excinfo:
        await repair_schema(pool, dim=8, allow_destructive=True, dim_verified=True)
    assert isinstance(excinfo.value.__cause__, RuntimeError)


@pytest.mark.asyncio
async def test_pg_store_init_propagates_migration_error_and_closes_pool(monkeypatch):
    """启动路径实证：``PgMemoryStore.init`` 必须抛 MigrationError（不是裸异常），
    并把已建成的池关掉——否则 ``_init_memory`` 会静默回退内存。"""
    import agentcore.memory.store as store_module

    pool = _FakePool(_FakeConn(fail_on="CREATE EXTENSION IF NOT EXISTS vector"))

    async def fake_create_pool(*args, **kwargs):
        return pool

    monkeypatch.setattr(store_module.asyncpg, "create_pool", fake_create_pool)
    store = store_module.PgMemoryStore("postgresql://x/y", dim=8)
    with pytest.raises(MigrationError):
        await store.init()
    assert store.pool is None
    assert pool.closed is True


# ---------------------------------------------------------------------------
# PG 用例（独立 schema 隔离）


@pytest_asyncio.fixture
async def schema_pool():
    schema = f"mig_{uuid.uuid4().hex[:8]}"
    admin = await asyncpg.connect(PG_URL)
    try:
        await admin.execute("CREATE EXTENSION IF NOT EXISTS vector")
        await admin.execute(f'CREATE SCHEMA "{schema}"')
    finally:
        await admin.close()
    pool = await asyncpg.create_pool(
        PG_URL,
        min_size=1,
        max_size=3,
        server_settings={"search_path": f"{schema},public"},
    )
    try:
        yield pool, schema
    finally:
        await pool.close()
        admin = await asyncpg.connect(PG_URL)
        try:
            await admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
        finally:
            await admin.close()


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_fresh_database_applies_baseline(schema_pool):
    pool, schema = schema_pool
    result = await migrate(pool, dim=8)
    assert result.applied == tuple(m.version for m in MIGRATIONS)
    assert result.current == MIGRATIONS[-1].version

    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT to_regclass('facts') IS NOT NULL")
        assert await conn.fetchval(
            "SELECT checksum FROM schema_migrations WHERE version='0001'"
        ) == checksum_of(BASELINE.path.read_text(encoding="utf-8"))
        tables = {
            r["tablename"]
            for r in await conn.fetch(
                "SELECT tablename FROM pg_tables WHERE schemaname=current_schema()"
            )
        }
    assert tables == set(DATA_TABLES) | set(NON_DATA_TABLES), (
        f"schema 与备份/迁移表清单漂移：{schema}"
    )


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_second_run_is_noop(schema_pool):
    pool, _ = schema_pool
    await migrate(pool, dim=8)
    again = await migrate(pool, dim=8)
    assert again.applied == ()
    assert again.current == MIGRATIONS[-1].version


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_status_reports_applied_and_pending(schema_pool):
    pool, _ = schema_pool
    await migrate(pool, dim=8)
    status = await migration_status(pool, dim=8)
    assert [a.version for a in status.applied] == [m.version for m in MIGRATIONS]
    assert status.pending == ()
    assert status.checksum_mismatches == ()
    assert status.current == MIGRATIONS[-1].version


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_checksum_mismatch_is_fatal(schema_pool, tmp_path):
    pool, _ = schema_pool
    await migrate(pool, dim=8)
    forged = _write_migration(tmp_path, "0001", "baseline", "SELECT 1;")
    with pytest.raises(ChecksumMismatchError, match="checksum mismatch"):
        await migrate(pool, dim=8, migrations=(forged, *MIGRATIONS[1:]))


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_database_newer_than_code_is_fatal(schema_pool):
    pool, _ = schema_pool
    await migrate(pool, dim=8)
    async with pool.acquire() as conn:
        await conn.execute(
            "INSERT INTO schema_migrations(version, name, checksum) "
            "VALUES('9999', 'future', 'x')"
        )
    with pytest.raises(SchemaTooNewError, match="newer than this code"):
        await migrate(pool, dim=8)


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_destructive_migration_requires_explicit_flag(schema_pool, tmp_path):
    pool, _ = schema_pool
    await migrate(pool, dim=8)
    new_version = f"{int(MIGRATIONS[-1].version) + 1:04d}"
    destructive = _write_migration(
        tmp_path,
        new_version,
        "destructive_probe",
        "CREATE TABLE destructive_probe(id int);",
    )
    destructive = Migration(
        version=destructive.version,
        name=destructive.name,
        path=destructive.path,
        destructive=True,
    )
    registry = (*MIGRATIONS, destructive)
    with pytest.raises(DestructiveMigrationRequired, match="destructive"):
        await migrate(pool, dim=8, migrations=registry)
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT to_regclass('destructive_probe')") is None

    result = await migrate(pool, dim=8, migrations=registry, allow_destructive=True)
    assert result.applied == (destructive.version,)
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT to_regclass('destructive_probe')")


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_failed_migration_rolls_back_and_releases_lock(schema_pool, tmp_path):
    pool, _ = schema_pool
    await migrate(pool, dim=8)
    broken_version = f"{int(MIGRATIONS[-1].version) + 1:04d}"
    broken = _write_migration(
        tmp_path,
        broken_version,
        "broken",
        "CREATE TABLE rollback_probe(id int); SELECT 1/0;",
    )
    # H1（REVIEW-ee39c8e..e55cab5）：执行期 PG 异常统一包成 MigrationError，
    # 原始异常必须留在 __cause__ 里（排障只看到 "migration failed" 不够）。
    with pytest.raises(MigrationError) as excinfo:
        await migrate(pool, dim=8, migrations=(*MIGRATIONS, broken))
    assert isinstance(excinfo.value.__cause__, asyncpg.PostgresError)

    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT to_regclass('rollback_probe')") is None
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM schema_migrations WHERE version=$1",
                broken.version,
            )
            == 0
        )
        # 事务失败后 session 级 advisory lock 必须在 finally 释放
        assert await conn.fetchval(
            "SELECT pg_try_advisory_lock($1::bigint)", MIGRATION_LOCK_KEY
        )
        await conn.fetchval("SELECT pg_advisory_unlock($1::bigint)", MIGRATION_LOCK_KEY)


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_concurrent_migration_waits_or_times_out(schema_pool):
    pool, _ = schema_pool
    async with pool.acquire() as holder:
        assert await holder.fetchval(
            "SELECT pg_try_advisory_lock($1::bigint)", MIGRATION_LOCK_KEY
        )
        try:
            with pytest.raises(MigrationLockTimeout, match="another instance"):
                await migrate(pool, dim=8, lock_wait_seconds=0.1)
        finally:
            await holder.fetchval(
                "SELECT pg_advisory_unlock($1::bigint)", MIGRATION_LOCK_KEY
            )
    # 锁释放后可以正常迁移
    assert (await migrate(pool, dim=8)).applied == tuple(m.version for m in MIGRATIONS)


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_repair_merges_legacy_sessions(schema_pool):
    pool, _ = schema_pool
    await migrate(pool, dim=8)
    async with pool.acquire() as conn:
        for _ in range(2):
            await conn.execute(
                "INSERT INTO sessions(user_id, group_id, scope) "
                "VALUES('u-legacy', NULL, 'private')"
            )
    repaired = await repair_schema(pool, dim=8)
    assert repaired["sessions_merged"] == 1
    assert repaired["unique_index_ok"] is True
    async with pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM sessions WHERE user_id='u-legacy'"
            )
            == 1
        )
        assert await conn.fetchval(
            "SELECT 1 FROM pg_indexes WHERE indexname='sessions_user_scope_key'"
        )


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_repair_dedupe_preserves_most_advanced_summary(schema_pool):
    pool, _ = schema_pool
    await migrate(pool, dim=8)
    async with pool.acquire() as conn:
        keep_id = await conn.fetchval(
            "INSERT INTO sessions(user_id, group_id, scope, summary, summary_upto_id) "
            "VALUES('u-summary', NULL, 'private', '旧摘要', 3) RETURNING id"
        )
        await conn.execute(
            "INSERT INTO sessions(user_id, group_id, scope, summary, summary_upto_id) "
            "VALUES('u-summary', NULL, 'private', '新摘要', 9)"
        )
        await conn.execute(
            "INSERT INTO sessions(user_id, group_id, scope, summary, summary_upto_id) "
            "VALUES('u-summary', NULL, 'private', '', 99)"
        )
        await conn.execute(
            "INSERT INTO sessions(user_id, group_id, scope, summary, summary_upto_id) "
            "VALUES('u-summary', NULL, 'private', '更完整的新摘要', 9)"
        )
    repaired = await repair_schema(pool, dim=8)
    assert repaired["sessions_merged"] == 3
    async with pool.acquire() as conn:
        row = await conn.fetchrow(
            "SELECT summary, summary_upto_id FROM sessions WHERE id=$1", keep_id
        )
    assert row["summary"] == "更完整的新摘要"
    assert row["summary_upto_id"] == 9


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_repair_facts_unique_index_dedupes_and_blocks_concurrent_inserts(
    schema_pool,
):
    import asyncio

    from agentcore.memory.store import PgMemoryStore

    pool, _ = schema_pool
    await migrate(pool, dim=8)
    async with pool.acquire() as conn:
        sid = await conn.fetchval(
            "INSERT INTO sessions(user_id, group_id, scope) "
            "VALUES('u-facts', NULL, 'private') RETURNING id"
        )
        for _ in range(2):
            await conn.execute(
                "INSERT INTO facts(user_id, session_id, content, embedding) "
                "VALUES($1,$2,'重复事实','[0.1,0,0,0,0,0,0,0]'::vector)",
                "u-facts",
                sid,
            )

    repaired = await repair_schema(pool, dim=8)
    assert repaired["facts_unique_index_ok"] is True
    async with pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT count(*) FROM facts WHERE user_id='u-facts' AND content='重复事实'"
            )
            == 1
        )
        assert await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_indexes "
            "WHERE schemaname=current_schema() AND indexname='facts_user_session_content_key')"
        )

    store = PgMemoryStore("unused", dim=8)
    store.pool = pool
    results = await asyncio.gather(
        store.save_fact("u-facts", "并发事实", [0.1] * 8, session_id=str(sid)),
        store.save_fact("u-facts", "并发事实", [0.1] * 8, session_id=str(sid)),
    )
    assert sorted(results) == [False, True]


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_unverified_dim_repair_preserves_existing_facts(schema_pool):
    """热更硬门槛：维度未证实时，repair 不得清空/改写已有记忆。

    复现路径：启动时 embedding 探测失败 → 回落到配置维度（与库中 vector 维度
    不同）+ 运维历史遗留 ``AGENT_MIGRATE_VECTOR=1``。旧实现会 TRUNCATE facts
    再 ALTER 到错误维度；修复后必须只回报 ``vector_blocked``，数据与列类型原样。
    """
    from agentcore.memory.store import PgMemoryStore

    pool, _ = schema_pool
    await migrate(pool, dim=8)
    async with pool.acquire() as conn:
        sid = await conn.fetchval(
            "INSERT INTO sessions(user_id, group_id, scope) "
            "VALUES('u-hot', NULL, 'private') RETURNING id"
        )
        for content in ("喜欢猫", "最近在学 Rust", "生日是 1 月 1 日"):
            await conn.execute(
                "INSERT INTO facts(user_id, session_id, content, embedding) "
                "VALUES($1,$2,$3,'[0.1,0,0,0,0,0,0,0]'::vector)",
                "u-hot",
                sid,
                content,
            )

    store = PgMemoryStore("unused", dim=8)
    store.pool = pool
    before = await store.list_facts_detailed("u-hot", session_id=str(sid))
    assert [d["content"] for d in before] == [
        "生日是 1 月 1 日",
        "最近在学 Rust",
        "喜欢猫",
    ]

    repaired = await repair_schema(pool, dim=16, allow_destructive=True)

    assert repaired["vector_migrated"] == []
    # facts 与 kb_chunks 同为 vector(8)，两者的破坏性迁移都必须被拒
    assert repaired["vector_blocked"] == ["facts", "kb_chunks"]
    async with pool.acquire() as conn:
        assert (
            await conn.fetchval(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid='facts'::regclass AND attname='embedding'"
            )
            == "vector(8)"
        ), "列类型不得被改写"
        assert await conn.fetchval("SELECT count(*) FROM facts") == 3, "记忆不得被清空"

    after = await store.list_facts_detailed("u-hot", session_id=str(sid))
    assert [d["content"] for d in after] == [d["content"] for d in before]
    assert [d["id"] for d in after] == [d["id"] for d in before]


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_verified_dim_repair_still_migrates_when_authorized(schema_pool):
    """授权路径不被收紧误伤：维度已证实 + 显式放行 → 仍执行 TRUNCATE+ALTER。

    只在隔离 schema 内跑，deliberately 接受数据清空——这正是运维显式授权的语义。
    """
    pool, _ = schema_pool
    await migrate(pool, dim=8)
    async with pool.acquire() as conn:
        sid = await conn.fetchval(
            "INSERT INTO sessions(user_id, group_id, scope) "
            "VALUES('u-mig', NULL, 'private') RETURNING id"
        )
        await conn.execute(
            "INSERT INTO facts(user_id, session_id, content, embedding) "
            "VALUES($1,$2,'会被清空的事实','[0.1,0,0,0,0,0,0,0]'::vector)",
            "u-mig",
            sid,
        )

    repaired = await repair_schema(
        pool, dim=16, allow_destructive=True, dim_verified=True
    )

    assert repaired["vector_migrated"] == ["facts", "kb_chunks"]
    assert repaired["vector_blocked"] == []
    async with pool.acquire() as conn:
        assert await conn.fetchval("SELECT count(*) FROM facts") == 0
        assert (
            await conn.fetchval(
                "SELECT format_type(atttypid, atttypmod) FROM pg_attribute "
                "WHERE attrelid='facts'::regclass AND attname='embedding'"
            )
            == "vector(16)"
        )


# ==========================================================================
# REVIEW-ee39c8e..e55cab5 M4 / L2 / L3
#
# CLI 与运行时维度同源、TRUNCATE+ALTER 原子、repair 持锁、status 退出码、
# create 不要求 DATABASE_URL。全部为纯 Python 用例（不依赖 PG）。
# ==========================================================================


def _load_migrate_cli():
    import importlib.util

    path = Path(__file__).resolve().parent.parent / "scripts" / "migrate.py"
    spec = importlib.util.spec_from_file_location("migrate_cli_under_test", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_resolve_dim_matches_runtime_probe(monkeypatch):
    """M4：CLI 维度必须来自 provider 探测（与运行时 probe_dim 同源）。

    记忆删除任务：返回值改为 ``(dim, verified)``——只有真实探测成功才允许
    破坏性维度迁移（否则 TRUNCATE 会按猜出来的维度清空已有记忆）。
    """
    import asyncio

    import agentcore.embedding as embedding

    cli = _load_migrate_cli()

    class _Client:
        dim = 2048
        dim_source = "probe"

        async def probe_dim(self):
            return 1024

    monkeypatch.setattr(embedding, "load_embedding_client_from_env", lambda: _Client())
    assert asyncio.run(cli._resolve_dim()) == (1024, True)


def test_resolve_dim_falls_back_to_config_on_probe_error(monkeypatch):
    import asyncio

    import agentcore.embedding as embedding

    cli = _load_migrate_cli()

    class _Client:
        dim = 2048
        dim_source = "unverified"

        async def probe_dim(self):
            raise RuntimeError("unreachable")

    monkeypatch.setattr(embedding, "load_embedding_client_from_env", lambda: _Client())
    monkeypatch.setenv("EMBEDDING_DIM", "512")
    assert asyncio.run(cli._resolve_dim()) == (512, False)


def test_resolve_dim_reports_unverified_when_probe_fell_back(monkeypatch):
    """probe_dim 内部回落配置维度（不抛异常）时，CLI 必须识别为"未证实"。"""
    import asyncio

    import agentcore.embedding as embedding

    cli = _load_migrate_cli()

    class _Client:
        dim = 2048
        dim_source = "fallback"

        async def probe_dim(self):
            return 2048

    monkeypatch.setattr(embedding, "load_embedding_client_from_env", lambda: _Client())
    assert asyncio.run(cli._resolve_dim()) == (2048, False)


def test_status_exits_nonzero_on_unknown_ledger(monkeypatch):
    """L2：库比代码新时 status 必须非零退出（原实现只打印）。"""
    import asyncio

    from agentcore.memory.migrate import MigrationStatus

    cli = _load_migrate_cli()
    status = MigrationStatus(
        applied=(),
        pending=(),
        unknown=("0009",),
        checksum_mismatches=(),
        current="0009",
        latest="0001",
    )

    async def fake_migration_status(_pool, *, dim):
        assert dim >= 1
        return status

    class _Pool:
        async def close(self):
            pass

    async def fake_pool(_url):
        return _Pool()

    monkeypatch.setattr(cli, "migration_status", fake_migration_status)
    monkeypatch.setattr(cli, "_pool", fake_pool)
    with pytest.raises(SystemExit) as exc:
        asyncio.run(cli._status("postgresql://u:p@127.0.0.1:5432/db"))
    assert exc.value.code == 1


def test_status_exits_nonzero_on_gap(monkeypatch):
    """L2：账本非前缀（空洞）同样非零退出。"""
    import asyncio

    from agentcore.memory.migrate import AppliedMigration, MigrationStatus

    cli = _load_migrate_cli()
    status = MigrationStatus(
        applied=(AppliedMigration("0002", "x", "sum", None, 1),),
        pending=(MIGRATIONS[0],),
        unknown=(),
        checksum_mismatches=(),
        current="0002",
        latest=MIGRATIONS[-1].version,
    )

    async def fake_migration_status(_pool, *, dim):
        return status

    class _Pool:
        async def close(self):
            pass

    async def fake_pool(_url):
        return _Pool()

    monkeypatch.setattr(cli, "migration_status", fake_migration_status)
    monkeypatch.setattr(cli, "_pool", fake_pool)
    with pytest.raises(SystemExit) as exc:
        asyncio.run(cli._status("postgresql://u:p@127.0.0.1:5432/db"))
    assert exc.value.code == 1


def test_create_does_not_require_database_url(monkeypatch):
    """L3：create 是纯文件操作，无 DATABASE_URL 也必须能跑。"""
    import sys

    cli = _load_migrate_cli()
    created = []
    monkeypatch.setattr(cli, "_create", lambda name: created.append(name))
    monkeypatch.setattr(cli, "load_dotenv", lambda *a, **k: None)

    def boom(*_a, **_k):
        raise AssertionError("create 不得解析 DATABASE_URL")

    monkeypatch.setattr(cli, "_db_url", boom)
    monkeypatch.setattr(sys, "argv", ["migrate.py", "create", "0002_x"])
    cli.main()
    assert created == ["0002_x"]


class _TxCM:
    def __init__(self, conn):
        self.conn = conn

    async def __aenter__(self):
        self.conn.in_tx = True
        return self

    async def __aexit__(self, *_exc):
        self.conn.in_tx = False
        return False


class _DimConn:
    """只实现 _ensure_vector_dim 用到的协议。"""

    def __init__(self, fail_on: str = ""):
        self.in_tx = False
        self.executed: list[tuple[bool, str]] = []
        self.fail_on = fail_on

    def transaction(self):
        return _TxCM(self)

    async def fetchrow(self, _sql, *_args):
        return {"t": "vector(1024)"}

    async def execute(self, sql, *_args):
        self.executed.append((self.in_tx, sql))
        if self.fail_on and self.fail_on in sql:
            raise RuntimeError("alter failed")


@pytest.mark.asyncio
async def test_vector_migration_truncate_and_alter_share_transaction():
    """M4：TRUNCATE 与 ALTER 必须同一事务——ALTER 失败时不得留下空表。"""
    from agentcore.memory.schema_repair import _ensure_vector_dim

    conn = _DimConn(fail_on="ALTER TABLE")
    with pytest.raises(RuntimeError, match="alter failed"):
        await _ensure_vector_dim(
            conn, "facts", 8, allow_destructive=True, dim_verified=True
        )

    by_sql = {sql: in_tx for in_tx, sql in conn.executed}
    assert by_sql["TRUNCATE TABLE facts"] is True, "TRUNCATE 必须在事务内"
    assert any(sql.startswith("ALTER TABLE facts") for sql in by_sql)


# ---------------------------------------------------------------------------
# 记忆删除任务：维度未证实时禁止破坏性迁移（热更不得清空已有记忆）
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_unverified_dim_refuses_destructive_vector_migration():
    """维度未证实（探测失败回落配置值）时，即使显式放行也不得 TRUNCATE/ALTER。"""
    from agentcore.memory.schema_repair import _ensure_vector_dim

    conn = _DimConn()
    blocked: list[str] = []
    changed = await _ensure_vector_dim(
        conn, "facts", 8, allow_destructive=True, blocked=blocked
    )

    assert changed is False
    assert conn.executed == [], "未证实维度下不得执行任何 DDL"
    assert blocked == ["facts"], "被拒绝的表必须回报给调用方"


@pytest.mark.asyncio
async def test_unverified_dim_refuses_even_with_env_flag(monkeypatch):
    """AGENT_MIGRATE_VECTOR=1 只代表"允许破坏性操作"，不代表"维度可信"。"""
    from agentcore.memory.schema_repair import _ensure_vector_dim

    monkeypatch.setenv("AGENT_MIGRATE_VECTOR", "1")
    conn = _DimConn()
    blocked: list[str] = []
    changed = await _ensure_vector_dim(conn, "facts", 8, blocked=blocked)

    assert changed is False
    assert conn.executed == []
    assert blocked == ["facts"]


@pytest.mark.asyncio
async def test_repair_reports_blocked_vector_tables_without_vector_ddl():
    """repair_schema 默认（未证实）不执行 vector TRUNCATE/ALTER。

    注意：会话合并、事实去重、唯一索引和 HNSW 等其他修复步骤仍会执行；
    本测试不再声称“库完全未动”。
    """
    conn = _FakeConn(fail_on="")
    result = await repair_schema(
        _FakePool(conn), dim=8, allow_destructive=True, dim_verified=False
    )

    assert result["vector_migrated"] == []
    assert result["vector_blocked"] == ["facts"]
    assert not any("TRUNCATE" in sql for sql in conn.executed)
    assert not any("ALTER TABLE" in sql for sql in conn.executed)
    assert any("DELETE FROM facts" in sql for sql in conn.executed), (
        "事实去重仍会执行，文案不得声称库保持原样"
    )
    assert any("CREATE UNIQUE INDEX" in sql for sql in conn.executed), (
        "唯一索引仍会执行"
    )


@pytest.mark.asyncio
async def test_disabled_destructive_repair_reports_dim_mismatch_as_skipped():
    """L3：未开 destructive 的维度不匹配必须显式回报 skipped，而非静默成功。"""
    from agentcore.memory.schema_repair import _ensure_vector_dim

    conn = _DimConn()
    skipped = []
    changed = await _ensure_vector_dim(
        conn, "facts", 8, allow_destructive=False, skipped=skipped
    )
    assert changed is False
    assert conn.executed == []
    assert skipped == [{"table": "facts", "current_dim": 1024, "expected_dim": 8}]


class _HnswDimConn:
    """按表返回 embedding 列类型的连接替身（hnsw 维度上限回归用）。"""

    def __init__(self, col_types: dict[str, str]):
        self.col_types = col_types
        self.executed: list[str] = []

    async def fetchval(self, sql, *args):
        if "pg_try_advisory_lock" in sql:
            return True
        if "SUM(n - 1)" in sql:
            return 0
        return None

    async def fetch(self, sql, *args):
        return []

    async def fetchrow(self, sql, *args):
        return {"t": self.col_types.get(args[0] if args else "", "vector(1024)")}

    def transaction(self):
        return _FakeTransaction()

    async def execute(self, sql, *args):
        self.executed.append(sql)


@pytest.mark.asyncio
async def test_repair_skips_hnsw_when_column_dim_exceeds_pgvector_limit(caplog):
    """pgvector 的 hnsw 只接受 ≤2000 维的 vector 列。

    超限的表不得发出 hnsw DDL（必然失败），且告警必须说清是维度超限——
    旧实现把任何失败都归因「pgvector too old」，运维会往错误方向排查。
    未超限的表仍照常尝试建索引。
    """
    conn = _HnswDimConn({"facts": "vector(2048)", "kb_chunks": "vector(1024)"})
    with caplog.at_level(logging.WARNING, logger="agentcore.memory.schema_repair"):
        result = await repair_schema(_FakePool(conn), dim=1024, allow_destructive=False)

    hnsw_sql = [sql for sql in conn.executed if "USING hnsw" in sql]
    assert not any("facts" in sql for sql in hnsw_sql), "超维度的表不得尝试建 hnsw"
    assert any("kb_chunks" in sql for sql in hnsw_sql), "未超限的表仍应尝试建 hnsw"
    assert result["hnsw_failed"] == 1
    assert result.get("hnsw_skipped") == ["facts"]

    facts_hnsw_logs = [
        r.getMessage()
        for r in caplog.records
        if "hnsw" in r.getMessage().lower() and "facts" in r.getMessage()
    ]
    assert facts_hnsw_logs, "被跳过的表必须打出告警"
    assert any("2000" in msg for msg in facts_hnsw_logs), "告警必须点明 2000 维上限"
    assert not any("too old" in msg for msg in facts_hnsw_logs), (
        "维度超限不得再归因 pgvector 太老"
    )


@pytest.mark.asyncio
async def test_repair_schema_returns_vector_skipped_without_destructive_flag():
    conn = _FakeConn(fail_on="")
    result = await repair_schema(_FakePool(conn), dim=8, allow_destructive=False)
    assert result["vector_blocked"] == []
    assert result["vector_skipped"] == [
        {"table": "facts", "current_dim": 4, "expected_dim": 8}
    ]


def test_report_skipped_vector_exits_nonzero_without_success(capsys):
    cli = _load_migrate_cli()
    with pytest.raises(SystemExit) as exc:
        cli._report_blocked(
            {
                "vector_skipped": [
                    {"table": "facts", "current_dim": 1024, "expected_dim": 8}
                ]
            }
        )
    captured = capsys.readouterr()
    assert exc.value.code == 1
    assert captured.out == ""
    assert "维度不匹配" in captured.err
    assert "跳过" in captured.err
    assert "修复完成" not in captured.err


@pytest.mark.asyncio
async def test_repair_cli_aligned_dims_still_succeeds(monkeypatch, capsys):
    cli = _load_migrate_cli()

    class _Pool:
        async def close(self):
            pass

    async def fake_repair(*_a, **_k):
        return {"vector_skipped": [], "vector_blocked": [], "skipped": False}

    async def fake_resolve_dim():
        return 8, True

    async def fake_pool(_url):
        return _Pool()

    monkeypatch.setattr(cli, "_resolve_dim", fake_resolve_dim)
    monkeypatch.setattr(cli, "_pool", fake_pool)
    monkeypatch.setattr(cli, "repair_schema", fake_repair)
    await cli._repair("postgresql://unused", allow_destructive=False)
    out = capsys.readouterr().out
    assert "修复完成" in out and "❌" not in out


def test_report_blocked_exits_nonzero_without_stdout_success(capsys):
    """REVIEW-410762e..workdir M2：被拒时 stdout 不得先出现成功字样。"""
    cli = _load_migrate_cli()
    with pytest.raises(SystemExit) as exc:
        cli._report_blocked({"vector_blocked": ["facts"]})
    captured = capsys.readouterr()
    assert exc.value.code == 1
    assert captured.out == ""
    assert "维度迁移被拒绝" in captured.err
    assert "未执行 vector TRUNCATE/ALTER" in captured.err


@pytest.mark.asyncio
async def test_repair_cli_blocked_exits_before_success_output(monkeypatch, capsys):
    """REVIEW-410762e..workdir M2：_repair 被拒时先报错退出，不打印修复完成。"""
    cli = _load_migrate_cli()

    class _Pool:
        async def close(self):
            pass

    async def fake_repair(*_args, **_kwargs):
        return {"vector_blocked": ["facts"]}

    async def fake_resolve_dim():
        return 8, False

    async def fake_pool(_url):
        return _Pool()

    monkeypatch.setattr(cli, "_resolve_dim", fake_resolve_dim)
    monkeypatch.setattr(cli, "_pool", fake_pool)
    monkeypatch.setattr(cli, "repair_schema", fake_repair)

    with pytest.raises(SystemExit) as exc:
        await cli._repair("postgresql://unused", allow_destructive=True)
    captured = capsys.readouterr()
    assert exc.value.code == 1
    assert captured.out == ""
    assert "维度迁移被拒绝" in captured.err


@pytest.mark.asyncio
async def test_repair_runs_destructive_migration_when_dim_verified():
    """维度已证实时，显式放行仍然生效（授权路径不被本次收紧误伤）。"""
    conn = _FakeConn(fail_on="")
    result = await repair_schema(
        _FakePool(conn), dim=8, allow_destructive=True, dim_verified=True
    )

    assert result["vector_migrated"] == ["facts"]
    assert result["vector_blocked"] == []
    assert any("TRUNCATE TABLE facts" in sql for sql in conn.executed)


class _AsyncCM:
    def __init__(self, value):
        self.value = value

    async def __aenter__(self):
        return self.value

    async def __aexit__(self, *_exc):
        return False


class _NoLockPool:
    def __init__(self, conn):
        self.conn = conn

    def acquire(self):
        return _AsyncCM(self.conn)


class _NoLockConn:
    async def fetchval(self, sql, *_args):
        if "pg_try_advisory_lock" in sql:
            return False
        return None

    async def execute(self, sql, *_args):
        raise AssertionError(f"拿不到锁时不得执行修复 SQL：{sql}")


@pytest.mark.asyncio
async def test_repair_skips_when_lock_held(monkeypatch):
    """M4/L14：repair 必须与迁移器共用 advisory lock；拿不到就跳过 DDL。"""
    import agentcore.memory.schema_repair as repair_mod

    monkeypatch.setattr(repair_mod, "LOCK_WAIT_SECONDS", 0.0)
    result = await repair_schema(_NoLockPool(_NoLockConn()), dim=8)
    assert result["skipped"] is True
    assert result["vector_migrated"] == []
    assert result["vector_blocked"] == []


class _CliNoLockPool(_NoLockPool):
    """CLI 会在 finally 里 close 池：复用 _NoLockConn 时补上 close。"""

    async def close(self) -> None:
        return None


def _patch_cli_pool(monkeypatch, cli, pool):
    async def fake_resolve_dim():
        return 8, True

    async def fake_pool(_url):
        return pool

    monkeypatch.setattr(cli, "_resolve_dim", fake_resolve_dim)
    monkeypatch.setattr(cli, "_pool", fake_pool)


@pytest.mark.asyncio
async def test_repair_cli_lock_skipped_exits_nonzero_without_success(
    monkeypatch, capsys
):
    """TODO-210：修复被 advisory lock 跳过时，repair 不得打印「修复完成」。

    用真实 ``repair_schema`` + 拿不到锁的假连接：``skipped=True`` 表示全部修复
    步骤**未执行**（不是部分成功），CLI 必须非零退出且 stdout 无成功字样。
    """
    import agentcore.memory.schema_repair as repair_mod

    cli = _load_migrate_cli()
    monkeypatch.setattr(repair_mod, "LOCK_WAIT_SECONDS", 0.0)
    _patch_cli_pool(monkeypatch, cli, _CliNoLockPool(_NoLockConn()))

    with pytest.raises(SystemExit) as exc:
        await cli._repair("postgresql://unused", allow_destructive=False)
    captured = capsys.readouterr()
    assert exc.value.code == 1
    assert captured.out == "", "锁跳过时 stdout 不得出现任何成功字样"
    assert "修复完成" not in captured.out
    assert "未执行" in captured.err


@pytest.mark.asyncio
async def test_up_cli_lock_skipped_exits_nonzero_without_success(monkeypatch, capsys):
    """TODO-210：up 的修复步骤被锁跳过时同样是非成功状态。

    迁移本身已成功（此处桩掉），但 repair 完全未执行：stdout 不得先打印
    「无待应用迁移」，退出码必须非零，提示需重试。
    """
    import agentcore.memory.schema_repair as repair_mod
    from agentcore.memory.migrate import MigrationResult

    cli = _load_migrate_cli()
    monkeypatch.setattr(repair_mod, "LOCK_WAIT_SECONDS", 0.0)
    _patch_cli_pool(monkeypatch, cli, _CliNoLockPool(_NoLockConn()))

    async def fake_migrate(_pool, *, dim, allow_destructive):
        return MigrationResult(
            applied=(), current=MIGRATIONS[-1].version, latest=MIGRATIONS[-1].version
        )

    monkeypatch.setattr(cli, "migrate", fake_migrate)

    with pytest.raises(SystemExit) as exc:
        await cli._up("postgresql://unused", allow_destructive=False)
    captured = capsys.readouterr()
    assert exc.value.code == 1
    assert captured.out == ""
    assert "无待应用迁移" not in captured.out
    assert "未执行" in captured.err


@pytest.mark.asyncio
async def test_up_cli_lock_free_still_reports_success(monkeypatch, capsys):
    """TODO-210 回归守卫：拿得到锁且维度已对齐时，up 仍照常报成功。"""
    from agentcore.memory.migrate import MigrationResult

    cli = _load_migrate_cli()
    pool = _FakePool(_HnswDimConn({"facts": "vector(8)", "kb_chunks": "vector(8)"}))
    _patch_cli_pool(monkeypatch, cli, pool)

    async def fake_migrate(_pool, *, dim, allow_destructive):
        return MigrationResult(
            applied=(), current=MIGRATIONS[-1].version, latest=MIGRATIONS[-1].version
        )

    monkeypatch.setattr(cli, "migrate", fake_migrate)

    await cli._up("postgresql://unused", allow_destructive=False)
    out = capsys.readouterr().out
    assert "无待应用迁移" in out
    assert "修复：" in out
    assert "❌" not in out


@pytest.mark.asyncio
async def test_up_cli_vector_blocked_exits_nonzero_without_success(monkeypatch, capsys):
    """TODO-210 回归守卫：up 的 vector 拒绝分支仍先报错退出，不打印成功。"""
    from agentcore.memory.migrate import MigrationResult

    cli = _load_migrate_cli()
    _patch_cli_pool(monkeypatch, cli, _FakePool(_FakeConn(fail_on="")))

    async def fake_resolve_dim():
        return 8, False

    async def fake_migrate(_pool, *, dim, allow_destructive):
        return MigrationResult(
            applied=(), current=MIGRATIONS[-1].version, latest=MIGRATIONS[-1].version
        )

    monkeypatch.setattr(cli, "_resolve_dim", fake_resolve_dim)
    monkeypatch.setattr(cli, "migrate", fake_migrate)

    with pytest.raises(SystemExit) as exc:
        await cli._up("postgresql://unused", allow_destructive=True)
    captured = capsys.readouterr()
    assert exc.value.code == 1
    assert captured.out == ""
    assert "维度迁移被拒绝" in captured.err


# ---------------------------------------------------------------------------
# PG 用例：默认维度与 hnsw 上限（真 pgvector，验证守卫不是纸面契约）
# ---------------------------------------------------------------------------


async def _pgvector_version(conn) -> tuple[int, ...]:
    raw = await conn.fetchval(
        "SELECT extversion FROM pg_extension WHERE extname='vector'"
    )
    return tuple(int(p) for p in (raw or "0").split(".") if p.isdigit())


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_pg_default_dim_creates_hnsw_index(schema_pool):
    """默认配置（``DEFAULT_DIM``）在真 pgvector 上必须真的建出 hnsw 索引。

    假连接替身只能证明「发了 DDL」；这里证明默认维度落在 pgvector 对 vector 列的
    2000 维上限之内，且索引确实建成（``hnsw_failed == 0``）。
    """
    pool, _ = schema_pool
    assert DEFAULT_DIM <= 2000, "默认维度必须在 pgvector hnsw 上限之内"
    async with pool.acquire() as conn:
        version = await _pgvector_version(conn)
    if version < (0, 5, 0):
        pytest.skip(f"pgvector {version} 没有 hnsw 访问方法（需 >= 0.5.0）")

    await migrate(pool, dim=DEFAULT_DIM)
    result = await repair_schema(pool, dim=DEFAULT_DIM)

    assert result["skipped"] is False
    assert result["hnsw_failed"] == 0
    assert result["hnsw_skipped"] == []
    async with pool.acquire() as conn:
        defs = {
            r["indexname"]: r["indexdef"]
            for r in await conn.fetch(
                "SELECT indexname, indexdef FROM pg_indexes "
                "WHERE schemaname=current_schema()"
            )
        }
    for name in ("facts_embedding_idx", "kb_chunks_embedding_idx"):
        assert name in defs, f"默认维度下必须建出 {name}，实际索引：{sorted(defs)}"
        assert "USING hnsw" in defs[name]


@pytest.mark.asyncio
@_PG_MARK
@pytest.mark.pg
async def test_pg_repair_skips_hnsw_for_over_limit_columns(schema_pool, caplog):
    """``vector(2048)`` 列在真 pgvector 上建不出 hnsw：修复必须跳过并说清原因。"""
    pool, _ = schema_pool
    await migrate(pool, dim=2048)
    with caplog.at_level(logging.WARNING, logger="agentcore.memory.schema_repair"):
        result = await repair_schema(pool, dim=2048, allow_destructive=False)

    assert result["skipped"] is False
    assert result["hnsw_skipped"] == ["facts", "kb_chunks"]
    assert result["hnsw_failed"] == 2

    async with pool.acquire() as conn:
        names = {
            r["indexname"]
            for r in await conn.fetch(
                "SELECT indexname FROM pg_indexes WHERE schemaname=current_schema()"
            )
        }
        if await _pgvector_version(conn) >= (0, 5, 0):
            # 前提核实：这一版 pgvector 确实拒绝超限维度（守卫不是多余的）。
            # 若将来 pgvector 放开上限，这里会失败——那时该重新评估守卫。
            with pytest.raises(asyncpg.PostgresError):
                async with conn.transaction():
                    await conn.execute(
                        "CREATE INDEX over_limit_probe ON facts "
                        "USING hnsw (embedding vector_cosine_ops)"
                    )
    assert "facts_embedding_idx" not in names
    assert "kb_chunks_embedding_idx" not in names

    hnsw_logs = [
        r.getMessage() for r in caplog.records if "hnsw" in r.getMessage().lower()
    ]
    assert len(hnsw_logs) == 2
    assert all("2000" in msg for msg in hnsw_logs)
    assert not any("too old" in msg for msg in hnsw_logs)
