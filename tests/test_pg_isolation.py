"""破坏性 PG 测试的端点隔离守卫（不连接任何数据库）。"""

import importlib.util
from pathlib import Path

import pytest


@pytest.fixture(scope="module")
def conftest_module():
    path = Path(__file__).resolve().parent / "conftest.py"
    spec = importlib.util.spec_from_file_location("pg_isolation_conftest", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@127.0.0.1:5432/yunbot_test",
        "postgresql://u:p@localhost/yunbot_test",
        "postgresql://u:p@localhost:5432/yunbot_test",
        "postgresql://u:p@[::1]:5432/yunbot_test",
        "postgresql://u:p@127.0.0.1:5432/other_test",
    ],
)
def test_production_endpoint_is_rejected_even_with_test_db_name(
    conftest_module, monkeypatch, url
):
    # CI 会设置 GITHUB_ACTIONS=true；本用例专门验证非 CI 环境的生产端点拦截。
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    assert conftest_module._is_production_db_endpoint(url) is True


@pytest.mark.parametrize(
    "url",
    [
        "postgresql://u:p@127.0.0.1:55432/yunbot_test",
        "postgresql://u:p@127.0.0.1:15432/yunbot_test",
        "postgresql://u:p@db.example/yunbot_test",
    ],
)
def test_independent_test_endpoint_is_allowed(conftest_module, monkeypatch, url):
    monkeypatch.setenv("GITHUB_ACTIONS", "false")
    assert conftest_module._is_production_db_endpoint(url) is False


def test_ci_service_is_explicitly_exempt(conftest_module, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    assert (
        conftest_module._is_production_db_endpoint(
            "postgresql://u:p@127.0.0.1:5432/qqagent_test"
        )
        is False
    )
