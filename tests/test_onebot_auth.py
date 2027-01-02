"""OneBot v11 反向 WS 鉴权键的回归：必须真正进入 NoneBot 适配器配置。

来源：issue #136。模板/文档长期写 ``ONEBOT_ONEV11_*``，但锁定版本的
``nonebot-adapter-onebot`` 字段别名是 ``onebot_v11_*``，NoneBot 的环境变量源
只认 ``ONEBOT_V11_ACCESS_TOKEN`` / ``ONEBOT_V11_SECRET``（及无前缀别名）。
旧键不会被读取，token 为 None 时适配器直接放行反向 WS，鉴权形同虚设。

这里用隔离 cwd + 子进程走真实 ``import bot`` 启动路径，既验证配置读取，
也验证反向 WS 对缺失/错误/正确 Authorization 的真实行为。
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent

_PROBE = """
import json
import bot
from nonebot import get_driver, get_plugin_config
from nonebot.adapters.onebot.v11.config import Config
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

cfg = get_plugin_config(Config)
result = {"token": cfg.onebot_access_token, "secret": cfg.onebot_secret, "ws": {}}
client = TestClient(get_driver().server_app)

def probe(headers):
    try:
        with client.websocket_connect("/onebot/v11/ws", headers=headers) as ws:
            return {"accepted": True}
    except WebSocketDisconnect as exc:
        return {"accepted": False, "code": exc.code, "reason": exc.reason}

token = cfg.onebot_access_token or "unset-token"
base = {"X-Self-ID": "10001"}
result["ws"]["missing"] = probe(base)
result["ws"]["wrong"] = probe({**base, "Authorization": "Bearer wrong-token"})
result["ws"]["correct"] = probe({**base, "Authorization": f"Bearer {token}"})
print("PROBE_RESULT=" + json.dumps(result, ensure_ascii=False))
"""


def _run_probe(tmp_path: Path, **env_updates: str) -> tuple[dict, str, str]:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "PYTHONPATH": str(_REPO_ROOT),
        "PYTHONUNBUFFERED": "1",
        # 隔离仓库根 .env：find_dotenv 从调用方文件路径向上找，不看 cwd，
        # 开发机 .env 里的 ONEBOT_V11_* 会污染探针（REVIEW-25cf3de..dae2db8 L12）。
        "PYTHON_DOTENV_DISABLED": "1",
    }
    env.update(env_updates)
    proc = subprocess.run(
        [sys.executable, "-c", _PROBE],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    combined = proc.stdout + proc.stderr
    assert proc.returncode == 0, f"子进程失败：\n{combined[-3000:]}"
    for line in proc.stdout.splitlines():
        if line.startswith("PROBE_RESULT="):
            return (
                json.loads(line.removeprefix("PROBE_RESULT=")),
                proc.stdout,
                proc.stderr,
            )
    raise AssertionError(f"缺少 PROBE_RESULT：\n{combined[-3000:]}")


class TestOneBotAuthEnv:
    def test_new_keys_configure_adapter_and_enforce_ws_auth(self, tmp_path):
        result, _stdout, _combined = _run_probe(
            tmp_path,
            ONEBOT_V11_ACCESS_TOKEN="new-token",
            ONEBOT_V11_SECRET="new-secret",
        )
        assert result["token"] == "new-token"
        assert result["secret"] == "new-secret"
        assert result["ws"]["missing"]["accepted"] is False
        assert result["ws"]["missing"]["code"] == 1008
        assert result["ws"]["wrong"]["accepted"] is False
        assert result["ws"]["wrong"]["code"] == 1008
        assert result["ws"]["correct"]["accepted"] is True

    def test_legacy_keys_are_mapped_with_warning(self, tmp_path):
        result, _stdout, log = _run_probe(
            tmp_path,
            ONEBOT_ONEV11_ACCESS_TOKEN="legacy-token",
            ONEBOT_ONEV11_SECRET="legacy-secret",
        )
        assert result["token"] == "legacy-token"
        assert result["secret"] == "legacy-secret"
        assert result["ws"]["missing"]["accepted"] is False
        assert result["ws"]["missing"]["code"] == 1008
        assert result["ws"]["wrong"]["accepted"] is False
        assert result["ws"]["wrong"]["code"] == 1008
        assert result["ws"]["correct"]["accepted"] is True
        assert "WARNING" in log
        assert "ONEBOT_ONEV11_ACCESS_TOKEN" in log
        assert "ONEBOT_V11_ACCESS_TOKEN" in log
        assert "ONEBOT_ONEV11_SECRET" in log
        assert "ONEBOT_V11_SECRET" in log
        assert "legacy-token" not in log
        assert "legacy-secret" not in log

    def test_new_keys_override_legacy_and_warn(self, tmp_path):
        result, _stdout, log = _run_probe(
            tmp_path,
            ONEBOT_V11_ACCESS_TOKEN="new-token",
            ONEBOT_V11_SECRET="new-secret",
            ONEBOT_ONEV11_ACCESS_TOKEN="legacy-token",
            ONEBOT_ONEV11_SECRET="legacy-secret",
        )
        assert result["token"] == "new-token"
        assert result["secret"] == "new-secret"
        assert result["ws"]["missing"]["accepted"] is False
        assert result["ws"]["wrong"]["accepted"] is False
        assert result["ws"]["correct"]["accepted"] is True
        assert "WARNING" in log
        assert "ONEBOT_ONEV11_ACCESS_TOKEN" in log
        assert "ONEBOT_ONEV11_SECRET" in log
        assert "legacy-token" not in log
        assert "legacy-secret" not in log

    def test_empty_new_key_falls_back_to_legacy(self, tmp_path):
        """空值新键不得遮蔽非空旧键（REVIEW-25cf3de..dae2db8 H1）。"""
        result, _stdout, log = _run_probe(
            tmp_path,
            ONEBOT_V11_ACCESS_TOKEN="",
            ONEBOT_V11_SECRET="",
            ONEBOT_ONEV11_ACCESS_TOKEN="legacy-token",
            ONEBOT_ONEV11_SECRET="legacy-secret",
        )
        assert result["token"] == "legacy-token"
        assert result["secret"] == "legacy-secret"
        assert result["ws"]["missing"]["accepted"] is False
        assert result["ws"]["missing"]["code"] == 1008
        assert result["ws"]["wrong"]["accepted"] is False
        assert result["ws"]["correct"]["accepted"] is True
        assert "WARNING" in log
        assert "ONEBOT_ONEV11_ACCESS_TOKEN" in log
        assert "legacy-token" not in log
        assert "legacy-secret" not in log

    def test_empty_new_and_legacy_keys_mean_no_auth(self, tmp_path):
        """新旧键都为空时如实无鉴权，不把空值当成「已配置」。"""
        result, _stdout, _log = _run_probe(
            tmp_path,
            ONEBOT_V11_ACCESS_TOKEN="",
            ONEBOT_V11_SECRET="",
            ONEBOT_ONEV11_ACCESS_TOKEN="",
            ONEBOT_ONEV11_SECRET="",
        )
        assert not result["token"]
        assert not result["secret"]
        assert result["ws"]["missing"]["accepted"] is True

