from __future__ import annotations

import functools
import json
import os
import shutil
import tempfile
from pathlib import Path

import pytest

_APP_ENV_PREFIXES = (
    "AGENT_",
    "LLM_",
    "SEARCH_",
    "EMBEDDING_",
    "ONEBOT_",
    "FEISHU_",
    "NAPCAT_",
    "POSTGRES_",
    "PG",
)
_EXTERNAL_ENV_PREFIXES = (
    "LLM_",
    "SEARCH_",
    "EMBEDDING_",
    "ONEBOT_",
    "FEISHU_",
    "NAPCAT_",
    "AGENT_HA_",
    "AGENT_DASHBOARD_",
)
_EXTERNAL_ENV_KEYS = {
    "AGENT_MUSIC_API_URL",
    "AGENT_WIKI_SITES",
    "AGENT_WIKI_BUDGET",
}
_APP_ENV_KEYS = {
    "DATABASE_URL",
    "WORKSPACE_DIR",
    "PERSONAS_DIR",
    "PERSONAS_DEFAULT",
    "SUPERUSERS",
    "ALLOWED_GROUPS",
    "BLOCKED_USERS",
    "DRIVER",
    "ENVIRONMENT",
    "HOST",
    "PORT",
    "LOG_LEVEL",
}
_STATE_PATHS = {
    "WORKSPACE_DIR": "workspace",
    "AGENT_SKILLS_DIR": "skills",
    "PERSONAS_DIR": "personas",
    "AGENT_CRON_DIR": "cron",
    "AGENT_LOG_DIR": "logs",
    "AGENT_ARCHIVE_DIR": "archive",
    "AGENT_BACKUP_DIR": "backups",
    "AGENT_BUDGET_DIR": "budget",
    "AGENT_LLM_PROVIDERS_FILE": "llm-providers.json",
    "AGENT_SEARCH_PROVIDERS_FILE": "search-providers.json",
    "AGENT_MCP_CONFIG_FILE": "state/mcp-servers.json",
    "AGENT_2FA_SECRET_FILE": "state/2fa-secret.json",
    "AGENT_NUDGE_CONFIG": "state/nudge.json",
    "AGENT_NUDGE_HOTSPOT_FILE": "state/nudge-hotspot.json",
    "AGENT_REBOOT_NOTICE_FILE": "state/reboot-notice.json",
    "AGENT_PUSH_STATE_FILE": "state/push-state.json",
    "AGENT_NOTIFY_BUDGET_FILE": "state/notify-budget.json",
    "AGENT_OUTBOX_FILE": "state/outbox.jsonl",
    "AGENT_DOC_DIR": "workspace/files",
    "AGENT_DOC_QUOTA": "state/doc_quota.json",
    "AGENT_MUSIC_CACHE_DIR": "cache/music",
    "AGENT_TTS_USAGE_FILE": "state/tts-usage.json",
    "AGENT_WEB_BACKUP_DIR": "backups/config",
    "AGENT_ENV_FILE": ".env",
    "AGENT_SSH_KNOWN_HOSTS": "ssh/known_hosts",
    "AGENT_SHUTDOWN_REPORT": "state/shutdown-report.json",
}
_LOCAL_ENDPOINTS = {
    "LLM_BASE_URL": "http://127.0.0.1:9/v1",
    "LLM_FALLBACK_BASE_URL": "http://127.0.0.1:9/v1",
    "SEARCH_BASE_URL": "http://127.0.0.1:9",
    "AGENT_MUSIC_API_URL": "http://127.0.0.1:9",
    "NAPCAT_HTTP_URL": "http://127.0.0.1:9",
    "AGENT_HA_BASE_URL": "http://127.0.0.1:9",
    "AGENT_DASHBOARD_URL": "http://127.0.0.1:9",
}

_test_state_root: Path | None = None
_original_environ: dict[str, str] | None = None
_original_nonebot_init = None
_original_load_dotenv = None
_original_wiki_sites = None


def _external_services_opted_in() -> bool:
    return os.getenv("YUNBOT_TEST_EXTERNAL_SERVICES", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _configure_test_environment() -> None:
    """在收集任何测试模块前隔离继承环境与运行状态。"""
    global _test_state_root, _original_environ, _original_nonebot_init
    global _original_load_dotenv, _original_wiki_sites

    if _test_state_root is not None:
        return

    _original_environ = dict(os.environ)
    _guard_test_database_url()
    os.environ.pop("DATABASE_URL", None)

    inherited = dict(os.environ)
    for key in tuple(os.environ):
        if key in _APP_ENV_KEYS or key.startswith(_APP_ENV_PREFIXES):
            os.environ.pop(key, None)
    if _external_services_opted_in():
        for key, value in inherited.items():
            if key in _EXTERNAL_ENV_KEYS or key.startswith(_EXTERNAL_ENV_PREFIXES):
                os.environ[key] = value
    else:
        os.environ.update(_LOCAL_ENDPOINTS)
        # MediaWiki 站点仍按默认集合注册，但未显式 mock 的请求只能打本地
        # 不可达端口，避免测试意外访问真实站点；页面来源 URL 保持不变。
        from agentcore.skills import wiki_lookup

        _original_wiki_sites = {
            site_id: dict(site) for site_id, site in wiki_lookup.SITES.items()
        }
        for site in wiki_lookup.SITES.values():
            site["api"] = "http://127.0.0.1:9"

    worker = os.getenv("PYTEST_XDIST_WORKER", "master")
    worker = "".join(c if c.isalnum() or c in "-_" else "_" for c in worker)
    root = Path(tempfile.mkdtemp(prefix=f"yunbot-pytest-{worker}-{os.getpid()}-"))
    _test_state_root = root
    os.environ["YUNBOT_TEST_WORKER"] = worker
    os.environ["YUNBOT_TEST_STATE_DIR"] = str(root)
    for key, relative in _STATE_PATHS.items():
        os.environ[key] = str(root / relative)

    # 子进程不会继承本进程的 nonebot.init 补丁；用 sitecustomize 在解释器
    # 启动时应用同一规则，显式 _env_file 路径仍受支持。
    os.environ["YUNBOT_TEST_ISOLATION"] = "1"
    support_dir = str(Path(__file__).with_name("isolation_support"))
    pythonpath = os.environ.get("PYTHONPATH", "")
    os.environ["PYTHONPATH"] = os.pathsep.join(
        part for part in (support_dir, pythonpath) if part
    )

    # NoneBot 的 ``_env_file=None`` 与空 tuple 都会回落到默认 .env；传一个只含
    # 空设备文件的非空 tuple 才能真正禁用默认文件。显式路径的调用仍受支持。
    import dotenv.main
    import nonebot

    _original_load_dotenv = dotenv.main.load_dotenv

    @functools.wraps(_original_load_dotenv)
    def _load_dotenv_without_default(dotenv_path=None, stream=None, *args, **kwargs):
        if dotenv_path is None and stream is None:
            return False
        return _original_load_dotenv(dotenv_path, stream, *args, **kwargs)

    dotenv.load_dotenv = _load_dotenv_without_default
    dotenv.main.load_dotenv = _load_dotenv_without_default

    _original_nonebot_init = nonebot.init

    @functools.wraps(_original_nonebot_init)
    def _init_without_default_dotenv(*, _env_file=None, **kwargs):
        if _env_file is None:
            _env_file = (os.devnull,)
        return _original_nonebot_init(_env_file=_env_file, **kwargs)

    nonebot.init = _init_without_default_dotenv


def pytest_configure(config) -> None:
    _configure_test_environment()


def pytest_unconfigure(config) -> None:
    global _test_state_root, _original_environ, _original_nonebot_init
    global _original_load_dotenv, _original_wiki_sites

    if _original_wiki_sites is not None:
        from agentcore.skills import wiki_lookup

        wiki_lookup.SITES.clear()
        wiki_lookup.SITES.update(_original_wiki_sites)
        _original_wiki_sites = None
    if _original_environ is not None:
        os.environ.clear()
        os.environ.update(_original_environ)
        _original_environ = None
    if _original_load_dotenv is not None:
        import dotenv.main

        dotenv.load_dotenv = _original_load_dotenv
        dotenv.main.load_dotenv = _original_load_dotenv
        _original_load_dotenv = None
    if _original_nonebot_init is not None:
        import nonebot

        nonebot.init = _original_nonebot_init
        _original_nonebot_init = None
    if _test_state_root is not None:
        shutil.rmtree(_test_state_root, ignore_errors=True)
        _test_state_root = None


@pytest.fixture(autouse=True)
def _isolate_personas_env(monkeypatch, tmp_path):
    """把人格运行目录关进每个用例的 tmp，避免回退到仓库 data/personas。

    ``PERSONAS_DIR`` 的优先级高于构造参数，因此这里继续删除它，保留显式
    传入目录的测试语义；无参调用则通过 patch 默认目录落到 tmp。
    """
    from agentcore.personas import manager as personas_mod

    monkeypatch.delenv("PERSONAS_DIR", raising=False)
    monkeypatch.delenv("PERSONAS_DEFAULT", raising=False)
    monkeypatch.setattr(personas_mod, "DEFAULT_PERSONAS_DIR", tmp_path / "personas")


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

    monkeypatch.setenv("AGENT_BUDGET_DIR", str(tmp_path / "_budget"))
    for key in (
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

    raw = os.getenv("SUPERUSERS", "")
    if raw and not raw.strip().startswith("["):
        os.environ["SUPERUSERS"] = json.dumps(
            [x.strip() for x in raw.split(",") if x.strip()]
        )


def _is_production_db_endpoint(test_url: str) -> bool:
    """当前生产 yunbot.service 使用 127.0.0.1:5432；测试库不得复用该端点。

    仅凭库名含 test/scratch 不足以证明隔离：同一实例上也能建同名测试库。
    GitHub Actions 的 PG service 是隔离 runner，仅豁免已知的 ``qqagent_test``。
    """
    import ipaddress
    import os
    import urllib.parse as up

    parsed = up.urlparse(test_url)
    host = (parsed.hostname or "").lower().rstrip(".")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        address = None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        host = str(address.ipv4_mapped)
    if host in {"localhost", "::1"}:
        host = "127.0.0.1"
    if host in {"host.docker.internal", "agent-demo-db-1", "yunbot-db-1"}:
        host = "127.0.0.1"

    is_local_production_endpoint = host == "127.0.0.1" and (parsed.port or 5432) == 5432
    if not is_local_production_endpoint:
        return False
    if os.getenv("GITHUB_ACTIONS", "").lower() == "true":
        db_name = parsed.path.lstrip("/").lower()
        return db_name != "qqagent_test"
    return True


def _guard_test_database_url() -> None:
    """PG 集成测试会 TRUNCATE 表，绝不允许指向生产库。"""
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
    import re

    db_name = up.urlparse(test_url).path.lstrip("/").lower()
    assert re.search(r"(?:^|[_-])(?:test|scratch)(?:$|[_-])", db_name), (
        f"TEST_DATABASE_URL 的库名 {db_name!r} 不含 test/scratch 独立标记，"
        "拒绝在疑似生产库上跑破坏性测试"
    )


@pytest.fixture(scope="session", autouse=True)
def _guard_destructive_pg_tests():
    """收集期守卫之后再检查一次，防止运行期环境被测试改写。"""
    _guard_test_database_url()


@pytest.fixture(scope="session", autouse=True)
def _strip_prod_database_url():
    """纵深防御：PG 用例一律走显式 TEST_DATABASE_URL。

    收集期配置已经剥离继承的 DATABASE_URL；这里再次删除，防止 session 期间
    有测试或插件把生产连接串重新注入进程。需要 DATABASE_URL 的用例必须显式
    monkeypatch.setenv。
    """
    import os

    removed = os.environ.pop("DATABASE_URL", None)
    if removed is not None:
        print(
            "\n[conftest] 已从测试进程剥离继承或运行期注入的 DATABASE_URL"
            "（PG 用例请用 TEST_DATABASE_URL）"
        )


@pytest.fixture(scope="session", autouse=True)
def _strip_site_specific_stats_scope():
    """剥离部署专属统计开关/白名单，保证用例不依赖本机配置。

    与 DATABASE_URL 同一类泄漏源（#91）：继承环境会令「默认关闭」「只采
    ALLOWED_GROUPS」一类用例被本机配置改变。需要的用例显式
    `monkeypatch.setenv`。
    """
    import os

    os.environ.pop("AGENT_GROUP_STATS", None)
    os.environ.pop("AGENT_GROUP_STATS_ALLOWED_GROUPS", None)
