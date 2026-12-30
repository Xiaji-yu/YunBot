"""收集期测试隔离的端到端回归。

这些用例故意用带毒的外部环境启动真实 pytest 子进程，避免只断言 conftest
源码形状；探针在 import 时拍快照，区分「收集前已隔离」与「夹具运行时才隔离」。
"""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

_STATE_KEYS = (
    "WORKSPACE_DIR",
    "AGENT_SKILLS_DIR",
    "PERSONAS_DIR",
    "AGENT_CRON_DIR",
    "AGENT_LOG_DIR",
    "AGENT_ARCHIVE_DIR",
    "AGENT_BACKUP_DIR",
    "AGENT_BUDGET_DIR",
    "AGENT_LLM_PROVIDERS_FILE",
    "AGENT_SEARCH_PROVIDERS_FILE",
    "AGENT_MCP_CONFIG_FILE",
    "AGENT_2FA_SECRET_FILE",
    "AGENT_NUDGE_CONFIG",
    "AGENT_NUDGE_HOTSPOT_FILE",
    "AGENT_REBOOT_NOTICE_FILE",
    "AGENT_PUSH_STATE_FILE",
    "AGENT_NOTIFY_BUDGET_FILE",
    "AGENT_OUTBOX_FILE",
    "AGENT_DOC_DIR",
    "AGENT_DOC_QUOTA",
    "AGENT_MUSIC_CACHE_DIR",
    "AGENT_TTS_USAGE_FILE",
    "AGENT_WEB_BACKUP_DIR",
    "AGENT_ENV_FILE",
    "AGENT_SSH_KNOWN_HOSTS",
    "AGENT_SHUTDOWN_REPORT",
)

_PROBE = """
import os
from pathlib import Path

COLLECTED = dict(os.environ)
STATE_KEYS = {state_keys!r}


def test_environment_was_isolated_before_collection():
    assert "DATABASE_URL" not in COLLECTED
    assert "DOTENV_LEAK" not in COLLECTED
    assert "LLM_API_KEY" not in COLLECTED
    assert "SEARCH_API_KEY" not in COLLECTED
    assert "EMBEDDING_API_KEY" not in COLLECTED
    assert "AGENT_HA_TOKEN" not in COLLECTED
    assert "NAPCAT_HTTP_TOKEN" not in COLLECTED
    assert "FEISHU_APP_SECRET" not in COLLECTED
    assert COLLECTED["LLM_BASE_URL"] == "http://127.0.0.1:9/v1"
    assert COLLECTED["AGENT_MUSIC_API_URL"] == "http://127.0.0.1:9"

    root = Path(COLLECTED["YUNBOT_TEST_STATE_DIR"])
    assert root.is_absolute()
    assert root.is_dir()
    assert root != Path(COLLECTED["YUNBOT_TEST_PROBE_CWD"]) / "inherited-state"
    for key in STATE_KEYS:
        path = Path(COLLECTED[key])
        assert path.is_absolute(), key
        assert root in path.parents, (key, path, root)
        assert not path.exists(), (key, path)


def test_dotenv_was_not_loaded_by_session_fixtures():
    assert "DOTENV_LEAK" not in os.environ
    assert "DATABASE_URL" not in os.environ


def test_runtime_state_paths_stay_isolated(tmp_path):
    from agentcore.personas import manager as personas_mod

    personas = personas_mod.DEFAULT_PERSONAS_DIR
    budget = Path(os.environ["AGENT_BUDGET_DIR"])
    assert personas.is_relative_to(tmp_path)
    assert budget.is_relative_to(tmp_path)


def test_wiki_http_endpoints_are_local_by_default():
    from agentcore.skills import wiki_lookup

    assert wiki_lookup.SITES
    assert {{site["api"] for site in wiki_lookup.SITES.values()}} == {{
        "http://127.0.0.1:9"
    }}
"""


def _run_pytest(
    tmp_path: Path,
    files: list[Path],
    *extra_args: str,
    external_services: bool = False,
    test_database_url: str | None = None,
):
    env = os.environ.copy()
    env["GITHUB_ACTIONS"] = "false"
    if test_database_url is not None:
        env["TEST_DATABASE_URL"] = test_database_url
    else:
        env.pop("TEST_DATABASE_URL", None)
    env.update(
        {
            "DATABASE_URL": "postgresql://test:test@db.invalid/production",
            "LLM_BASE_URL": "https://llm.invalid/v1",
            "LLM_API_KEY": "poisoned-llm-key",
            "SEARCH_API_KEY": "poisoned-search-key",
            "EMBEDDING_API_KEY": "poisoned-embedding-key",
            "AGENT_HA_TOKEN": "poisoned-ha-token",
            "NAPCAT_HTTP_TOKEN": "poisoned-napcat-token",
            "FEISHU_APP_SECRET": "poisoned-feishu-secret",
            "SUPERUSERS": "12345",
            "ALLOWED_GROUPS": "67890",
            "AGENT_CONFIG": str(tmp_path / "poison-config.yaml"),
            "AGENT_REBOOT_CMD": '["systemctl","restart","yunbot"]',
            "AGENT_SSH_HOSTS": "poison=root@db.invalid",
            "AGENT_WEB_TOKEN": "poison-web-token",
            "AGENT_CRON_DIR": str(tmp_path / "inherited-state" / "cron"),
            "YUNBOT_TEST_STATE_DIR": str(tmp_path / "inherited-state"),
            "YUNBOT_TEST_PROBE_CWD": str(tmp_path),
            "PYTHONPATH": os.pathsep.join(
                filter(
                    None,
                    [str(ROOT / "tests"), str(ROOT), env.get("PYTHONPATH", "")],
                )
            ),
            "PYTEST_ADDOPTS": "",
        }
    )
    if external_services:
        env["YUNBOT_TEST_EXTERNAL_SERVICES"] = "1"
    else:
        env.pop("YUNBOT_TEST_EXTERNAL_SERVICES", None)
    return subprocess.run(
        [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "conftest",
            "--confcutdir",
            str(tmp_path),
            *extra_args,
            *(str(path) for path in files),
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


_OPT_IN_PROBE = """
import os
from pathlib import Path

COLLECTED = dict(os.environ)


def test_external_services_opt_in_preserves_only_external_configuration():
    assert COLLECTED["LLM_BASE_URL"] == "https://llm.invalid/v1"
    assert COLLECTED["LLM_API_KEY"]
    assert "DATABASE_URL" not in COLLECTED
    assert "DOTENV_LEAK" not in COLLECTED
    assert "SUPERUSERS" not in COLLECTED
    assert "ALLOWED_GROUPS" not in COLLECTED
    assert "AGENT_CONFIG" not in COLLECTED
    assert "AGENT_REBOOT_CMD" not in COLLECTED
    assert "AGENT_SSH_HOSTS" not in COLLECTED
    assert "AGENT_WEB_TOKEN" not in COLLECTED
    root = Path(COLLECTED["YUNBOT_TEST_STATE_DIR"])
    assert root.is_absolute()
    assert root in Path(COLLECTED["AGENT_CRON_DIR"]).parents
"""


_PARENT_PROBE = """
import os

import nonebot
from dotenv import load_dotenv
from nonebot import get_driver


def test_default_dotenv_is_disabled_in_pytest_process():
    load_dotenv()
    assert "DOTENV_LEAK" not in os.environ
    assert "DATABASE_URL" not in os.environ


def test_nonebot_init_is_isolated_in_pytest_process():
    os.environ.pop("HOST", None)
    os.environ.pop("PORT", None)
    nonebot.init()
    cfg = get_driver().config
    assert str(cfg.host) != "127.0.0.2", cfg.host
    assert cfg.port != 18099, cfg.port
"""


_XDIST_PROBE = """
import json
import os
from pathlib import Path

COLLECTED = dict(os.environ)


def test_report_worker_state_root():
    Path({output!r}).write_text(
        json.dumps(
            {{
                "root": COLLECTED["YUNBOT_TEST_STATE_DIR"],
                "worker": COLLECTED.get("YUNBOT_TEST_WORKER"),
            }}
        ),
        encoding="utf-8",
    )
"""


def test_python_subprocesses_do_not_read_default_dotenv(tmp_path: Path):
    (tmp_path / ".env").write_text("HOST=127.0.0.2\nPORT=18099\n", encoding="utf-8")
    env = os.environ.copy()
    env["YUNBOT_TEST_ISOLATION"] = "1"
    env["PYTHONPATH"] = os.pathsep.join(
        filter(
            None,
            [
                str(ROOT / "tests" / "isolation_support"),
                str(ROOT),
                env.get("PYTHONPATH", ""),
            ],
        )
    )
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import nonebot; nonebot.init(); "
            "from nonebot import get_driver; "
            "cfg = get_driver().config; "
            "assert str(cfg.host) != '127.0.0.2', cfg.host",
        ],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def _run_python_with_poisoned_dotenv(tmp_path: Path, script: str):
    (tmp_path / ".env").write_text(
        "DOTENV_LEAK=from-dotenv\n"
        "DATABASE_URL=postgresql://test:[REDACTED:url_credentials]@db.invalid/production\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    assert env["YUNBOT_TEST_ISOLATION"] == "1"
    assert str(ROOT / "tests" / "isolation_support") in env["PYTHONPATH"].split(
        os.pathsep
    )
    env["PYTHONPATH"] = os.pathsep.join(
        filter(None, [str(ROOT), env.get("PYTHONPATH", "")])
    )
    return subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_bot_subprocess_does_not_reload_default_dotenv(tmp_path: Path):
    result = _run_python_with_poisoned_dotenv(
        tmp_path,
        "import dotenv.main, os\n"
        f"dotenv.main.find_dotenv = lambda *a, **k: {str(tmp_path / '.env')!r}\n"
        "import bot\n"
        "assert 'DOTENV_LEAK' not in os.environ, os.environ.get('DOTENV_LEAK')\n"
        "assert 'DATABASE_URL' not in os.environ, os.environ.get('DATABASE_URL')\n",
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_backup_cli_subprocess_does_not_reload_default_dotenv(tmp_path: Path):
    script = (
        "import dotenv.main, os, runpy, sys\n"
        f"dotenv.main.find_dotenv = lambda *a, **k: {str(tmp_path / '.env')!r}\n"
        "sys.argv = ['backup_db.py', '--help']\n"
        "try:\n"
        f"    runpy.run_path({str(ROOT / 'scripts' / 'backup_db.py')!r}, run_name='__main__')\n"
        "except SystemExit as exc:\n"
        "    assert exc.code == 0, exc.code\n"
        "assert 'DOTENV_LEAK' not in os.environ, os.environ.get('DOTENV_LEAK')\n"
        "assert 'DATABASE_URL' not in os.environ, os.environ.get('DATABASE_URL')\n"
    )
    result = _run_python_with_poisoned_dotenv(tmp_path, script)

    assert result.returncode == 0, result.stdout + result.stderr
    combined = result.stdout + result.stderr
    assert "DOTENV_LEAK" not in combined
    assert "db.invalid/production" not in combined


def test_parent_process_blocks_default_dotenv_and_nonebot_env(tmp_path: Path):
    (tmp_path / ".env").write_text(
        "DOTENV_LEAK=from-dotenv\n"
        "DATABASE_URL=postgresql://test:[REDACTED:url_credentials]@db.invalid/production\n"
        "HOST=127.0.0.2\n"
        "PORT=18099\n",
        encoding="utf-8",
    )
    probe = tmp_path / "test_parent_probe.py"
    probe.write_text(textwrap.dedent(_PARENT_PROBE), encoding="utf-8")

    result = _run_pytest(tmp_path, [probe])

    assert result.returncode == 0, result.stdout + result.stderr


def test_embedded_pytest_restores_process_environment(tmp_path: Path):
    probe = tmp_path / "test_embedded_probe.py"
    probe.write_text("def test_ok():\n    pass\n", encoding="utf-8")
    script = textwrap.dedent(
        f"""
        import os
        import sys

        import pytest

        sys.path.insert(0, {str(ROOT / "tests")!r})
        os.environ.pop("TEST_DATABASE_URL", None)
        os.environ.pop("YUNBOT_TEST_EXTERNAL_SERVICES", None)
        sentinel = {{
            "DATABASE_URL": "postgresql://test:[REDACTED:url_credentials]@db.invalid/production",
            "YUNBOT_TEST_STATE_DIR": {str(tmp_path / "old-state")!r},
            "YUNBOT_TEST_ISOLATION": "sentinel",
            "PYTHONPATH": "sentinel-pythonpath",
            "AGENT_CRON_DIR": {str(tmp_path / "old-cron")!r},
            "LLM_BASE_URL": "https://sentinel.invalid/v1",
            "HOST": "127.0.0.2",
        }}
        os.environ.update(sentinel)
        rc = pytest.main(
            [
                "-q",
                "-p",
                "conftest",
                "--confcutdir",
                {str(tmp_path)!r},
                {str(probe)!r},
            ]
        )
        assert rc == 0, rc
        for key, value in sentinel.items():
            assert os.environ.get(key) == value, (key, os.environ.get(key), value)
        """
    )
    result = subprocess.run(
        [sys.executable, "-c", script],
        cwd=tmp_path,
        env=os.environ.copy(),
        capture_output=True,
        text=True,
        timeout=120,
    )

    assert result.returncode == 0, result.stdout + result.stderr


def test_external_services_require_explicit_opt_in(tmp_path: Path):
    (tmp_path / ".env").write_text("DOTENV_LEAK=from-dotenv\n", encoding="utf-8")
    probe = tmp_path / "test_opt_in_probe.py"
    probe.write_text(textwrap.dedent(_OPT_IN_PROBE), encoding="utf-8")

    result = _run_pytest(tmp_path, [probe], external_services=True)

    assert result.returncode == 0, result.stdout + result.stderr


def test_production_pg_endpoint_is_rejected_before_collection(tmp_path: Path):
    sentinel = tmp_path / "probe-imported"
    probe = tmp_path / "test_pg_guard_probe.py"
    probe.write_text(
        "from pathlib import Path\n"
        f"Path({str(sentinel)!r}).write_text('imported', encoding='utf-8')\n"
        "def test_should_not_be_collected():\n"
        "    pass\n",
        encoding="utf-8",
    )

    result = _run_pytest(
        tmp_path,
        [probe],
        test_database_url="postgresql://test:test@127.0.0.1:5432/yunbot_test",
    )

    assert result.returncode != 0, result.stdout + result.stderr
    assert "TEST_DATABASE_URL 不得指向当前生产端点" in result.stdout + result.stderr
    assert not sentinel.exists(), "危险 TEST_DATABASE_URL 应在收集探针前被拒绝"


def test_xdist_workers_use_distinct_state_roots(tmp_path: Path):
    import json

    probes = []
    outputs = []
    for index in range(2):
        output = tmp_path / f"worker-{index}.json"
        probe = tmp_path / f"test_worker_probe_{index}.py"
        probe.write_text(_XDIST_PROBE.format(output=str(output)), encoding="utf-8")
        probes.append(probe)
        outputs.append(output)

    result = _run_pytest(tmp_path, probes, "-n", "2", "--dist", "loadfile")

    assert result.returncode == 0, result.stdout + result.stderr
    reports = [json.loads(path.read_text(encoding="utf-8")) for path in outputs]
    assert {report["worker"] for report in reports} == {"gw0", "gw1"}
    assert len({report["root"] for report in reports}) == 2
    for report in reports:
        assert report["worker"] in Path(report["root"]).name


def test_collection_uses_isolated_environment_and_state(tmp_path: Path):
    (tmp_path / ".env").write_text(
        "DOTENV_LEAK=from-dotenv\n"
        "DATABASE_URL=postgresql://test:test@db.invalid/dotenv-production\n"
        "SUPERUSERS=12345\n"
        "LLM_API_KEY=dotenv-llm-key\n",
        encoding="utf-8",
    )
    probe = tmp_path / "test_probe.py"
    probe.write_text(
        textwrap.dedent(_PROBE).format(state_keys=_STATE_KEYS), encoding="utf-8"
    )

    result = _run_pytest(tmp_path, [probe])

    assert result.returncode == 0, result.stdout + result.stderr
