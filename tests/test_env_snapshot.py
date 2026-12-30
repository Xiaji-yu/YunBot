"""env_snapshot（出生环境快照）测试：锁 prime() 的顺序不变量与快照内容。

来源：2026-10-12 线上事故——改 .env 给 ALLOWED_GROUPS 加白名单群后 /reboot，
戳一戳 ACL 读的仍是进程里旧的白名单（``load_dotenv`` override=False 注入的旧值
被 execv 原样带给新进程，且新进程的 load_dotenv 刷不掉）。修复把「抓快照 →
load_dotenv」收进 :func:`~agentcore.env_snapshot.prime`，reboot 的 re-exec 只带
出生 environ。reboot 路径的回归在 ``test_reboot.py::TestReExecPristineEnv``。
"""

import logging
import os

import pytest


@pytest.fixture(autouse=True)
def _reset_snapshot(monkeypatch):
    """每个用例都从「无快照」开始——快照是模块级全局，防跨用例泄漏。"""
    from agentcore import env_snapshot

    monkeypatch.setattr(env_snapshot, "_snapshot", None)
    yield


class TestPrime:
    def test_capture_happens_before_dotenv_load(self, monkeypatch, tmp_path):
        """顺序不变量：快照里不能有 .env 派生键，os.environ 里要有。

        顺序反了（先 load_dotenv 再 capture）快照就被污染，execv 重启仍拿旧值
        ——2026-10-12 事故的根因侧。
        """
        from agentcore import env_snapshot

        monkeypatch.delenv("AGENT_TEST_PRIME_KEY", raising=False)
        env_file = tmp_path / ".env"
        env_file.write_text("AGENT_TEST_PRIME_KEY=from-file\n", encoding="utf-8")

        env_snapshot.prime(env_file)

        assert os.environ["AGENT_TEST_PRIME_KEY"] == "from-file"
        assert "AGENT_TEST_PRIME_KEY" not in (env_snapshot.pristine_environ() or {})
        # L3（REVIEW-1e0f5ae..a0a6bb4）：prime 直接写真实 os.environ（绕过
        # monkeypatch），不清理会泄漏进同进程的后续用例
        os.environ.pop("AGENT_TEST_PRIME_KEY", None)

    def test_prime_keeps_override_false_semantics(self, monkeypatch, tmp_path):
        """出生时就有的键（真实环境变量）不被 .env 覆盖，且原样进快照——
        env > .env 的优先级模型不能因修复改变。"""
        from agentcore import env_snapshot

        monkeypatch.setenv("AGENT_TEST_PRIME_KEY", "from-shell")
        env_file = tmp_path / ".env"
        env_file.write_text("AGENT_TEST_PRIME_KEY=from-file\n", encoding="utf-8")

        env_snapshot.prime(env_file)

        assert os.environ["AGENT_TEST_PRIME_KEY"] == "from-shell"
        snapshot = env_snapshot.pristine_environ() or {}
        assert snapshot.get("AGENT_TEST_PRIME_KEY") == "from-shell"
        # L3：同上——setenv 的键由 monkeypatch 恢复，但 prime 可能注入的
        # 其它键不会；显式清掉本用例引入的键（setenv 键 pop 后 monkeypatch
        # 仍会按记录恢复，双保险无害）
        os.environ.pop("AGENT_TEST_PRIME_KEY", None)

    def test_prime_without_explicit_path_uses_agent_env_file(
        self, monkeypatch, tmp_path
    ):
        """未传显式路径时按 AGENT_ENV_FILE 定位文件（可带首尾空白）。"""
        from agentcore import env_snapshot

        monkeypatch.delenv("AGENT_TEST_ENVFILE_KEY", raising=False)
        env_file = tmp_path / "custom.env"
        env_file.write_text("AGENT_TEST_ENVFILE_KEY=from-agent-env-file\n")
        monkeypatch.setenv("AGENT_ENV_FILE", f"  {env_file}  ")
        try:
            env_snapshot.prime()
            assert os.environ.get("AGENT_TEST_ENVFILE_KEY") == "from-agent-env-file"
        finally:
            os.environ.pop("AGENT_TEST_ENVFILE_KEY", None)

    def test_prime_explicit_path_takes_precedence_over_agent_env_file(
        self, monkeypatch, tmp_path
    ):
        from agentcore import env_snapshot

        monkeypatch.delenv("AGENT_TEST_EXPLICIT_KEY", raising=False)
        monkeypatch.delenv("AGENT_TEST_ENVFILE_ONLY_KEY", raising=False)
        explicit = tmp_path / "explicit.env"
        explicit.write_text("AGENT_TEST_EXPLICIT_KEY=from-explicit\n")
        fallback = tmp_path / "fallback.env"
        fallback.write_text("AGENT_TEST_ENVFILE_ONLY_KEY=from-fallback\n")
        monkeypatch.setenv("AGENT_ENV_FILE", str(fallback))
        try:
            env_snapshot.prime(explicit)
            assert os.environ.get("AGENT_TEST_EXPLICIT_KEY") == "from-explicit"
            assert "AGENT_TEST_ENVFILE_ONLY_KEY" not in os.environ
        finally:
            os.environ.pop("AGENT_TEST_EXPLICIT_KEY", None)
            os.environ.pop("AGENT_TEST_ENVFILE_ONLY_KEY", None)

    def test_prime_without_agent_env_file_uses_default_dotenv(
        self, monkeypatch, tmp_path
    ):
        """AGENT_ENV_FILE 未设置时保持默认 CWD 下 .env 的既有行为。"""
        from agentcore import env_snapshot

        monkeypatch.delenv("AGENT_ENV_FILE", raising=False)
        monkeypatch.delenv("AGENT_TEST_DEFAULT_DOTENV_KEY", raising=False)
        monkeypatch.chdir(tmp_path)
        (tmp_path / ".env").write_text("AGENT_TEST_DEFAULT_DOTENV_KEY=from-default\n")
        try:
            env_snapshot.prime()
            assert os.environ.get("AGENT_TEST_DEFAULT_DOTENV_KEY") == "from-default"
        finally:
            os.environ.pop("AGENT_TEST_DEFAULT_DOTENV_KEY", None)

    def test_prime_missing_agent_env_file_warns_without_crashing(
        self, monkeypatch, tmp_path, caplog
    ):
        """AGENT_ENV_FILE 指向不存在的文件：只告警，不让启动崩掉。"""
        from agentcore import env_snapshot

        missing = tmp_path / "does-not-exist.env"
        monkeypatch.setenv("AGENT_ENV_FILE", str(missing))
        with caplog.at_level(logging.WARNING, logger="agentcore.env_snapshot"):
            env_snapshot.prime()
        messages = [r.getMessage() for r in caplog.records]
        assert any(str(missing) in m for m in messages), messages

    def test_prime_missing_explicit_file_warns_without_crashing(self, tmp_path, caplog):
        from agentcore import env_snapshot

        missing = tmp_path / "explicit-missing.env"
        with caplog.at_level(logging.WARNING, logger="agentcore.env_snapshot"):
            env_snapshot.prime(missing)
        messages = [r.getMessage() for r in caplog.records]
        assert any(str(missing) in m for m in messages), messages


class TestPrimeDriftWarning:
    """P5：进程环境（Compose 注入）与 env 文件同名键不一致时启动告警。"""

    def test_warns_on_mismatched_overlapping_key_without_values(
        self, monkeypatch, tmp_path, caplog
    ):
        from agentcore import env_snapshot

        env_file = tmp_path / ".env"
        env_file.write_text("AGENT_TEST_DRIFT_KEY=file-secret-value\n")
        monkeypatch.setenv("AGENT_TEST_DRIFT_KEY", "process-secret-value")
        with caplog.at_level(logging.WARNING, logger="agentcore.env_snapshot"):
            env_snapshot.prime(env_file)
        messages = [r.getMessage() for r in caplog.records]
        drift = [m for m in messages if "AGENT_TEST_DRIFT_KEY" in m]
        assert drift, messages
        assert "Web" in drift[0] and "覆盖" in drift[0]
        assert "file-secret-value" not in caplog.text
        assert "process-secret-value" not in caplog.text
        # override=False 仍是硬约束：进程环境值不变
        assert os.environ["AGENT_TEST_DRIFT_KEY"] == "process-secret-value"
        os.environ.pop("AGENT_TEST_DRIFT_KEY", None)

    def test_no_warning_when_overlapping_values_match(
        self, monkeypatch, tmp_path, caplog
    ):
        from agentcore import env_snapshot

        env_file = tmp_path / ".env"
        env_file.write_text("AGENT_TEST_SAME_KEY=same-value\n")
        monkeypatch.setenv("AGENT_TEST_SAME_KEY", "same-value")
        with caplog.at_level(logging.WARNING, logger="agentcore.env_snapshot"):
            env_snapshot.prime(env_file)
        assert not any("AGENT_TEST_SAME_KEY" in r.getMessage() for r in caplog.records)

    def test_no_warning_for_keys_not_present_in_both(
        self, monkeypatch, tmp_path, caplog
    ):
        from agentcore import env_snapshot

        env_file = tmp_path / ".env"
        env_file.write_text("AGENT_TEST_FILE_ONLY_KEY=from-file\n")
        monkeypatch.setenv("AGENT_TEST_PROCESS_ONLY_KEY", "from-process")
        try:
            with caplog.at_level(logging.WARNING, logger="agentcore.env_snapshot"):
                env_snapshot.prime(env_file)
            assert not any(
                "AGENT_TEST_FILE_ONLY_KEY" in r.getMessage()
                or "AGENT_TEST_PROCESS_ONLY_KEY" in r.getMessage()
                for r in caplog.records
            )
        finally:
            os.environ.pop("AGENT_TEST_FILE_ONLY_KEY", None)


class TestCapture:
    def test_pristine_environ_none_before_capture(self):
        from agentcore import env_snapshot

        assert env_snapshot.pristine_environ() is None

    def test_capture_is_idempotent(self, monkeypatch):
        """重复调用沿用第一次结果——启动路径上的二次调用不会混入 .env 派生值。"""
        from agentcore import env_snapshot

        monkeypatch.delenv("AGENT_TEST_PRIME_KEY", raising=False)
        first = env_snapshot.capture()
        monkeypatch.setenv("AGENT_TEST_PRIME_KEY", "late")
        second = env_snapshot.capture()
        assert "AGENT_TEST_PRIME_KEY" not in first
        assert "AGENT_TEST_PRIME_KEY" not in second

    def test_returned_copy_does_not_mutate_global(self, monkeypatch):
        """capture()/pristine_environ() 返回副本——调用方改动不污染全局快照。"""
        from agentcore import env_snapshot

        snap = env_snapshot.capture()
        snap["AGENT_TEST_INJECTED"] = "x"
        assert "AGENT_TEST_INJECTED" not in (env_snapshot.pristine_environ() or {})
