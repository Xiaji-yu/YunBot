"""独立 LLM provider 配置工具（status / migrate / reset）回归测试。"""

from __future__ import annotations

import importlib.util
import os
import stat
import subprocess
import sys
from pathlib import Path

import pytest

from agentcore.llm import providers as ps

ROOT = Path(__file__).resolve().parent.parent


def _load_llm_config():
    spec = importlib.util.spec_from_file_location(
        "llm_config_script", ROOT / "scripts" / "llm_config.py"
    )
    assert spec and spec.loader
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


llm_config = _load_llm_config()

_LLM_ENV_KEYS = (
    "LLM_MODEL",
    "LLM_BASE_URL",
    "LLM_API_KEY",
    "LLM_MODELS",
    "LLM_FALLBACK_MODEL",
    "LLM_FALLBACK_BASE_URL",
    "LLM_FALLBACK_API_KEY",
)


@pytest.fixture(autouse=True)
def _isolate_llm_env(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_ENV_FILE", str(tmp_path / "absent.env"))
    for name in _LLM_ENV_KEYS:
        monkeypatch.delenv(name, raising=False)


def _set_env(
    monkeypatch,
    *,
    model="nas-model",
    base="http://nas-llm:8000/v1",
    key="sk-nas-cli-secret-123",
):
    monkeypatch.setenv("LLM_MODEL", model)
    monkeypatch.setenv("LLM_BASE_URL", base)
    monkeypatch.setenv("LLM_API_KEY", key)


class TestStatus:
    def test_missing_file_is_reported_without_secret(
        self, tmp_path, monkeypatch, capsys
    ):
        _set_env(monkeypatch)
        path = tmp_path / "providers.json"
        assert llm_config.main(["status", "--path", str(path)]) == 0
        captured = capsys.readouterr()
        out = captured.out + captured.err
        assert f"provider_file: {path}" in out
        assert "exists: no" in out
        assert "valid: no" in out
        assert "usable: no" in out
        assert "env_usable: yes" in out
        assert "env_drift: none" in out
        assert "sk-nas-cli-secret-123" not in out

    def test_json_output_is_machine_readable_and_safe(
        self, tmp_path, monkeypatch, capsys
    ):
        _set_env(monkeypatch)
        path = tmp_path / "providers.json"
        assert llm_config.main(["status", "--path", str(path), "--json"]) == 0
        out = capsys.readouterr().out
        assert "sk-nas-cli-secret-123" not in out
        report = llm_config.json.loads(out)
        assert report["exists"] is False
        assert report["usable"] is False
        assert report["env_usable"] is True
        assert report["env_drift"] == []

    def test_invalid_file_reason_does_not_echo_contents(
        self, tmp_path, monkeypatch, capsys
    ):
        _set_env(monkeypatch)
        path = tmp_path / "providers.json"
        path.write_text(
            '{"api_key": "sk-in-file-secret", broken',
            encoding="utf-8",
        )
        assert llm_config.main(["status", "--path", str(path)]) == 0
        out = capsys.readouterr().out
        assert "exists: yes" in out
        assert "valid: no" in out
        assert "usable: no" in out
        assert "providers_file_invalid" in out
        assert "sk-in-file-secret" not in out

    def test_reports_usable_file_and_env_drift_field_names_only(
        self, tmp_path, monkeypatch, capsys
    ):
        file_key = "sk-file-secret-abc"
        env_key = "sk-env-secret-xyz"
        _set_env(
            monkeypatch,
            model="file-model",
            base="http://file-llm:8000/v1",
            key=file_key,
        )
        path = tmp_path / "providers.json"
        assert llm_config.main(["migrate", "--path", str(path)]) == 0
        capsys.readouterr()
        _set_env(
            monkeypatch,
            model="env-model",
            base="http://env-llm:8000/v1",
            key=env_key,
        )
        assert llm_config.main(["status", "--path", str(path)]) == 0
        captured = capsys.readouterr()
        out = captured.out + captured.err
        assert "valid: yes" in out
        assert "usable: yes" in out
        assert "env_usable: yes" in out
        assert "env_drift: model, base_url, api_key" in out
        assert file_key not in out and env_key not in out


class TestMigrate:
    @pytest.mark.parametrize(
        "overrides",
        [
            {"LLM_API_KEY": ""},
            {"LLM_API_KEY": "..."},
            {"LLM_MODEL": "..."},
            {"LLM_BASE_URL": "https://example.com/v1"},
        ],
    )
    def test_refuses_without_usable_env_and_writes_nothing(
        self, tmp_path, monkeypatch, capsys, overrides
    ):
        _set_env(monkeypatch)
        for name, value in overrides.items():
            monkeypatch.setenv(name, value)
        path = tmp_path / "providers.json"
        assert llm_config.main(["migrate", "--path", str(path)]) == 1
        captured = capsys.readouterr()
        assert not path.exists()
        assert "not written" in (captured.out + captured.err)
        assert "sk-nas-cli-secret-123" not in (captured.out + captured.err)

    def test_writes_0600_verifies_and_does_not_leak_key(
        self, tmp_path, monkeypatch, capsys
    ):
        _set_env(monkeypatch)
        path = tmp_path / "nested" / "providers.json"
        assert llm_config.main(["migrate", "--path", str(path)]) == 0
        captured = capsys.readouterr()
        assert path.exists()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        loaded = ps.load(path)
        assert loaded.active == loaded.providers[0].id
        assert loaded.providers[0].model == "nas-model"
        assert loaded.providers[0].api_key == "sk-nas-cli-secret-123"
        assert "migrated 1 providers" in captured.out
        assert "sk-nas-cli-secret-123" not in captured.out + captured.err

    def test_existing_file_is_backed_up_0600_before_overwrite(
        self, tmp_path, monkeypatch, capsys
    ):
        path = tmp_path / "providers.json"
        old_key = "sk-old-provider-secret"
        new_key = "sk-new-provider-secret"
        _set_env(
            monkeypatch,
            model="old-model",
            base="http://old-llm:8000/v1",
            key=old_key,
        )
        assert llm_config.main(["migrate", "--path", str(path)]) == 0
        capsys.readouterr()
        _set_env(
            monkeypatch,
            model="new-model",
            base="http://new-llm:8000/v1",
            key=new_key,
        )
        assert llm_config.main(["migrate", "--path", str(path)]) == 0
        captured = capsys.readouterr()
        backups = sorted((tmp_path / "backups").glob(f"{path.name}.*.bak"))
        assert len(backups) == 1, "覆盖已有 provider 文件前必须备份"
        assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
        old = ps.load(backups[0])
        assert old.providers[0].model == "old-model"
        new = ps.load(path)
        assert new.providers[0].model == "new-model"
        out = captured.out + captured.err
        assert "backup:" in out
        assert old_key not in out and new_key not in out

    def test_symlink_fails_closed(
        self, tmp_path, monkeypatch, capsys, symlinks_supported
    ):
        target = tmp_path / "target.json"
        ps.save(
            ps.ProviderConfig(
                active="a",
                providers=[
                    ps.Provider("a", "A", "openai", "http://a", "old", "k-target")
                ],
            ),
            target,
        )
        before = target.read_bytes()
        path = tmp_path / "providers.json"
        path.symlink_to(target)
        _set_env(monkeypatch)
        assert llm_config.main(["migrate", "--path", str(path)]) == 1
        captured = capsys.readouterr()
        assert path.is_symlink()
        assert target.read_bytes() == before
        assert "symlink" in captured.err
        assert "sk-nas-cli-secret-123" not in captured.out + captured.err


class TestReset:
    def test_backs_up_0600_then_removes_and_restart_can_remigrate(
        self, tmp_path, monkeypatch, capsys
    ):
        _set_env(monkeypatch)
        path = tmp_path / "providers.json"
        assert llm_config.main(["migrate", "--path", str(path)]) == 0
        capsys.readouterr()
        assert llm_config.main(["reset", "--path", str(path)]) == 0
        captured = capsys.readouterr()
        assert not path.exists()
        backups = sorted((tmp_path / "backups").glob(f"{path.name}.*.bak"))
        assert len(backups) == 1
        assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600
        assert ps.load(backups[0]).providers[0].model == "nas-model"
        out = captured.out + captured.err
        assert str(backups[0]) in out
        assert "sk-nas-cli-secret-123" not in out

        restarted = ps.ensure_migrated(llm_config._current_cfg(), path)
        assert [p.model for p in restarted.providers] == ["nas-model"]
        assert path.exists()
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    def test_missing_file_is_idempotent(self, tmp_path, capsys):
        path = tmp_path / "providers.json"
        assert llm_config.main(["reset", "--path", str(path)]) == 0
        captured = capsys.readouterr()
        assert "nothing to reset" in captured.out
        assert not path.exists()
        assert not (tmp_path / "backups").exists()

    def test_symlink_fails_closed_without_reading_or_deleting(
        self, tmp_path, capsys, symlinks_supported
    ):
        target = tmp_path / "target.json"
        target.write_text('{"api_key": "sk-target-secret"}', encoding="utf-8")
        before = target.read_bytes()
        path = tmp_path / "providers.json"
        path.symlink_to(target)
        assert llm_config.main(["reset", "--path", str(path)]) == 1
        captured = capsys.readouterr()
        assert path.is_symlink()
        assert target.read_bytes() == before
        assert "symlink" in captured.err
        assert "sk-target-secret" not in captured.out + captured.err


def test_cli_subprocess_migrate_status_reset(tmp_path):
    path = tmp_path / "cli" / "providers.json"
    secret = "sk-cli-subprocess-secret"
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": os.environ.get("HOME", ""),
        "LANG": os.environ.get("LANG", "C.UTF-8"),
        "PYTHONIOENCODING": "utf-8",
        "AGENT_ENV_FILE": str(tmp_path / "absent.env"),
        "AGENT_LLM_PROVIDERS_FILE": str(path),
        "LLM_MODEL": "cli-model",
        "LLM_BASE_URL": "http://cli-llm:8000/v1",
        "LLM_API_KEY": secret,
    }

    def run(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "llm_config.py"), *args],
            env=env,
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )

    migrated = run("migrate")
    assert migrated.returncode == 0, migrated.stderr
    assert path.exists()
    assert stat.S_IMODE(path.stat().st_mode) == 0o600

    status = run("status")
    assert status.returncode == 0, status.stderr
    assert "exists: yes" in status.stdout
    assert "usable: yes" in status.stdout

    reset = run("reset")
    assert reset.returncode == 0, reset.stderr
    assert not path.exists()
    assert list((path.parent / "backups").glob(f"{path.name}.*.bak"))

    combined = "".join(p.stdout + p.stderr for p in (migrated, status, reset))
    assert secret not in combined
