import json

import pytest


@pytest.fixture(autouse=True)
def _isolate_personas_env(monkeypatch):
    """防止开发者/CI 设置的 PERSONAS_DIR / PERSONAS_DEFAULT 污染人格相关测试。

    注意：这是「隔离」而非「屏蔽」——两者的行为由 test_personas.py 里的显式
    用例正向覆盖，避免该分支永不执行。
    """
    monkeypatch.delenv("PERSONAS_DIR", raising=False)
    monkeypatch.delenv("PERSONAS_DEFAULT", raising=False)


@pytest.fixture(autouse=True)
def _isolate_llm_providers(monkeypatch, tmp_path):
    """多 provider 文件关进 tmp：否则启动期迁移会把真实 key 带进测试。

    ``LLMClient.__init__`` 只读文件、不迁移；迁移由插件初始化调用
    ``ensure_migrated``。但只要有测试显式触发迁移/写 provider，就必须落在
    tmp——2026-10-19 的教训同一类：编排层测试忘桩会把测试值写进真实配置。
    """
    monkeypatch.setenv("AGENT_LLM_PROVIDERS_FILE", str(tmp_path / "llm-providers.json"))
    # 共享客户端是进程单例：不重置会把上一个用例的 provider 配置带进来
    import sys

    mod = sys.modules.get("agentcore.skills.registry")
    client = getattr(mod, "_shared_llm_client", None) if mod else None
    if client is not None:
        client._provider_cfg = None
        client._provider_active = None
        try:
            client.reload_providers()
        except Exception:
            pass


@pytest.fixture(autouse=True)
def _isolate_search_providers(monkeypatch, tmp_path):
    """多搜索源文件关进 tmp：否则 _load_providers 读本地 data/search-providers.json
    （含真实 key）让「未配置」类用例变成真搜索。隔离到不存在的 tmp 路径，
    强制回落 env 单配置（与 _isolate_llm_providers 同口径）。
    """
    monkeypatch.setenv(
        "AGENT_SEARCH_PROVIDERS_FILE", str(tmp_path / "no-search-providers.json")
    )


@pytest.fixture(autouse=True)
def _isolate_totp(monkeypatch, tmp_path):
    """2FA secret 关进 tmp：否则读本地 data/2fa-secret.json，写入用例拿不到
    匹配的滚动码。隔离到 tmp，测试用 totp.current_code(load_or_create_secret())
    生成当期码。"""
    monkeypatch.setenv("AGENT_2FA_SECRET_FILE", str(tmp_path / "2fa-secret.json"))


@pytest.fixture(autouse=True)
def _isolate_web_twofa(monkeypatch, tmp_path_factory):
    """Web 写面 2FA 开关状态关进独立 tmp，避免测试写脏仓库 data/state/web-2fa.json。"""
    from plugins.qq_agent_adapter import web_twofa

    path = tmp_path_factory.mktemp("web-2fa") / "web-2fa.json"
    monkeypatch.setattr(web_twofa, "STATE_FILE", path)


@pytest.fixture(autouse=True)
def _isolate_web_password(monkeypatch, tmp_path_factory):
    """Web 访问密码状态与哈希迭代关进独立 tmp 目录，并预置既有用例默认凭据 ``t0ken``。

    否则所有 Web 回归都会被首次登录强制改密拦住，且测试可能写脏仓库
    ``data/state/web-password.json``。独立目录避免污染使用 ``tmp_path`` 的
    备份回归。强制改密用例自行删除该文件进入初始态。
    """
    import base64
    import hashlib
    import json

    from plugins.qq_agent_adapter import web_password

    path = tmp_path_factory.mktemp("web-password") / "web-password.json"
    monkeypatch.setattr(web_password, "PASSWORD_FILE", path)
    monkeypatch.setattr(web_password, "PBKDF2_ITERATIONS", 1000)
    salt = b"test-salt-16byte"
    digest = hashlib.pbkdf2_hmac("sha256", b"t0ken", salt, 1000, dklen=32)
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "algorithm": "pbkdf2_sha256",
                "iterations": 1000,
                "salt": base64.b64encode(salt).decode("ascii"),
                "hash": base64.b64encode(digest).decode("ascii"),
                "updated_at": 0,
            }
        ),
        encoding="utf-8",
    )


@pytest.fixture(autouse=True)
def _isolate_docs(monkeypatch, tmp_path):
    """把文档临时区与按次配额关进 tmp。

    文档现在落在 ``workspace/files/``（跟随 WORKSPACE_DIR），若不隔离，带
    file 段的用例会把测试文件写进仓库工作区，并让后续用例读到假的「最近文件」。
    """
    monkeypatch.setenv("AGENT_DOC_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("AGENT_DOC_QUOTA", str(tmp_path / "state" / "doc_quota.json"))
    monkeypatch.setenv("AGENT_DOC_QUOTA_MB", "500")


@pytest.fixture(autouse=True)
def _isolate_budget_env(monkeypatch, tmp_path):
    """隔离成本预算的 env 与账本目录。

    评审 REVIEW-bbd8913..f6dffcc.md 的 M7：``agentcore.budget._default`` 在 **import 期**
    固化环境变量与相对路径（``data/budget``）。开发者本地若开了
    ``AGENT_BUDGET_ENFORCE=1`` 且仓库内 ``data/budget/`` 已超限，会让 test_engine.py
    等用例整片变成「今日预算已用完」（实测 24 failed / 13 passed）。
    这里把账本指向 tmp_path 并清掉相关 env，避免测试受本地状态影响、
    也避免测试写脏仓库的 data/budget。
    """
    import agentcore.budget as budget_mod

    for key in (
        "AGENT_BUDGET_DIR",
        "AGENT_BUDGET_DAILY_TOKENS",
        "AGENT_BUDGET_ENFORCE",
        "AGENT_PRICE_PROMPT_PER_M",
        "AGENT_PRICE_COMPLETION_PER_M",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        budget_mod, "_default", budget_mod.CostBudget(root=tmp_path / "_budget")
    )


@pytest.fixture(autouse=True)
def _isolate_notify_budget(monkeypatch, tmp_path):
    """把共享打扰预算关进 tmp，并重置进程单例。

    ``agentcore.scheduler.notify_budget.get_notify_budget`` 是懒建进程单例，
    缺省路径是 CWD 相对的 ``data/state/notify-budget.json``。不隔离有两个后果：
    ① 测试把真实 QQ/群号写进仓库的 data/state（隐私纪律）；② 同一进程里的用例
    互相记账——test_scheduler 的每日上限用例会读到上一个用例留下的计数，
    而 test_nudge 注入的未来时间戳会让 _prune 把当天的桶挤掉（上限静默失效）。
    与 _isolate_budget_env 同口径：env 与单例一起隔离。
    """
    import agentcore.scheduler.notify_budget as nb_mod

    monkeypatch.delenv("AGENT_NOTIFY_DAILY_LIMIT", raising=False)
    monkeypatch.setenv("AGENT_NOTIFY_BUDGET_FILE", str(tmp_path / "notify-budget.json"))
    monkeypatch.setattr(nb_mod, "_default", nb_mod.NotifyBudget())


@pytest.fixture
def symlinks_supported(tmp_path):
    """符号链接可用性探测。

    部分平台（未开启开发者模式的 Windows、受限容器）会**静默丢弃**符号链接：
    ``symlink_to`` 不报错但链接不存在，导致链接相关断言假失败。此类平台直接跳过，
    避免把「平台不支持」误报成「安全属性回归」。
    """
    target = tmp_path / ".symlink_target"
    target.write_text("x", encoding="utf-8")
    probe = tmp_path / ".symlink_probe"
    try:
        probe.symlink_to(target)
    except (OSError, NotImplementedError) as e:
        pytest.skip(f"当前平台无法创建符号链接：{e}")
    if not probe.is_symlink():
        pytest.skip("当前平台创建符号链接后不可见（静默丢弃），跳过链接相关用例")
    return True


@pytest.fixture(scope="session", autouse=True)
def _normalize_superusers_env():
    """与 bot.py 相同的归一化：逗号/裸数字形式转 JSON 数组。

    nonebot pydantic v2 要求 SUPERUSERS 是 set[str]，裸数字会被 dotenv 推断为
    int 直接让 nonebot.init() 校验失败（H4：插件 import 冒烟测试依赖 init）。
    """
    import os
    from pathlib import Path

    if Path(".env").is_file():
        from dotenv import load_dotenv

        load_dotenv(Path(".env"), override=False)
    raw = os.getenv("SUPERUSERS", "")
    if raw and not raw.strip().startswith("["):
        os.environ["SUPERUSERS"] = json.dumps(
            [x.strip() for x in raw.split(",") if x.strip()]
        )


def _is_production_db_endpoint(test_url: str) -> bool:
    """当前生产 yunbot.service 使用 127.0.0.1:5432；测试库不得复用该端点。

    仅凭库名含 test/scratch 不足以证明隔离：同一实例上也能建同名测试库。
    GitHub Actions 的 PG service 是隔离 runner，显式豁免以保持 CI 可跑。
    """
    import os
    import urllib.parse as up

    if os.getenv("GITHUB_ACTIONS", "").lower() == "true":
        return False
    parsed = up.urlparse(test_url)
    host = (parsed.hostname or "").lower()
    if host in {"localhost", "127.0.0.1", "::1"}:
        host = "127.0.0.1"
    return host == "127.0.0.1" and (parsed.port or 5432) == 5432


@pytest.fixture(scope="session", autouse=True)
def _guard_destructive_pg_tests():
    """PG 集成测试会 TRUNCATE 表，绝不允许指向生产库。

    教训：一次端到端验证误用 DATABASE_URL（生产库）执行了 TRUNCATE，
    清空了真实会话历史——所以把「测试库不能等于生产库」变成硬断言。
    用 `python scripts/scratch_db.py create` 生成 TEST_DATABASE_URL。

    夹具定义序即实例化序（L10，REVIEW-a0a6bb4..6745556）：本夹具必须在
    _normalize_superusers_env（load_dotenv 注入 .env）**之后**——否则 .env
    来源的 DATABASE_URL 在比对时尚未进环境，比对退化恒过；并必须在
    _strip_prod_database_url **之前**（剥离后就读不到了）。
    """
    import os
    import urllib.parse as up

    test_url = (os.getenv("TEST_DATABASE_URL") or "").strip()
    if not test_url:
        return
    prod_url = (os.getenv("DATABASE_URL") or "").strip()
    assert test_url != prod_url, (
        "TEST_DATABASE_URL 不能与 DATABASE_URL 相同：这些测试会清空表数据。"
        "请用 scripts/scratch_db.py create 建独立临时库。"
    )
    assert not _is_production_db_endpoint(test_url), (
        "TEST_DATABASE_URL 不得指向当前生产端点 127.0.0.1:5432：这些测试会清空表数据。"
        "请使用独立测试实例（如 127.0.0.1:55432/yunbot_test）。"
    )
    db_name = up.urlparse(test_url).path.lstrip("/").lower()
    assert any(t in db_name for t in ("test", "scratch")), (
        f"TEST_DATABASE_URL 的库名 {db_name!r} 不含 test/scratch，拒绝在疑似生产库上跑破坏性测试"
    )


@pytest.fixture(scope="session", autouse=True)
def _strip_prod_database_url():
    """机制化根治 .env 泄漏源（M6，REVIEW-1e0f5ae..a0a6bb4；#91 结构性根因）。

    `_normalize_superusers_env` 在 .env 存在时 load_dotenv 把**全部键**注入测试
    进程——真实 DATABASE_URL（生产库）随之进来，防误连一直靠个别测试文件
    自觉 delenv（test_db_skills.py 文件头自证此负担）。这里统一在加载后删掉
    DATABASE_URL：PG 用例一律走显式 TEST_DATABASE_URL（CI 即如此），需要
    DATABASE_URL 的用例必须显式 monkeypatch.setenv。夹具定义序
    load_dotenv → guard（比对时生产值仍在环境里）→ 本夹具剥离
    （L10，REVIEW-a0a6bb4..6745556）。
    """
    import os

    removed = os.environ.pop("DATABASE_URL", None)
    if removed is not None:
        print(
            "\n[conftest] 已从测试进程剥离 .env 注入的 DATABASE_URL"
            "（PG 用例请用 TEST_DATABASE_URL）"
        )


@pytest.fixture(scope="session", autouse=True)
def _strip_site_specific_stats_scope():
    """剥离 .env 里的部署专属统计开关/白名单，保证用例不依赖本机配置。

    与 DATABASE_URL 同一类泄漏源（#91）：`load_dotenv` 会把
    `AGENT_GROUP_STATS` / `AGENT_GROUP_STATS_ALLOWED_GROUPS` 注入测试进程，
    令「默认关闭」「只采 ALLOWED_GROUPS」一类用例被本机配置改变。需要的
    用例显式 `monkeypatch.setenv`。
    """
    import os

    os.environ.pop("AGENT_GROUP_STATS", None)
    os.environ.pop("AGENT_GROUP_STATS_ALLOWED_GROUPS", None)
