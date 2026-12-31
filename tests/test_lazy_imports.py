"""重型可选依赖不得在未启用时随模块导入而加载。"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run_isolated(code: str, tmp_path: Path) -> None:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(tmp_path),
        "AGENT_GROUP_STATS": "0",
        "AGENT_GROUP_ARCHIVE": "0",
    }
    result = subprocess.run(
        [sys.executable, "-IB", "-c", code, str(ROOT), str(tmp_path)],
        env=env,
        capture_output=True,
        text=True,
    )
    assert result.returncode == 0, result.stderr


def test_groupstats_import_skips_jieba_while_disabled(tmp_path):
    code = """
import sys
sys.path.insert(0, sys.argv[1])
from agentcore import groupstats
assert not groupstats.enabled()
assert not groupstats.archive_enabled()
loaded = [m for m in sys.modules if m == "jieba" or m.startswith("jieba.")]
raise SystemExit(f"jieba loaded: {loaded}" if loaded else 0)
"""
    _run_isolated(code, tmp_path)


def test_mcp_empty_manager_skips_sdk_until_used(tmp_path):
    code = """
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from agentcore.mcp.config import MCPServerConfig
from agentcore.mcp.confirm import ConfirmationGate
from agentcore.mcp.drafts import DraftStore
from agentcore.mcp.manager import MCPManager
from agentcore.skills.registry import SkillRegistry

def sdk_modules():
    return [m for m in sys.modules if m == "mcp" or m.startswith("mcp.")]

assert not sdk_modules(), sdk_modules()

cfg = MCPServerConfig(
    id="off",
    name="Off",
    transport="http",
    url="https://example.invalid/mcp",
    enabled=False,
)
manager = MCPManager(
    [cfg],
    SkillRegistry(),
    ConfirmationGate(),
    DraftStore(Path(sys.argv[2]) / "drafts"),
    output_root=Path(sys.argv[2]) / "workspace",
)

async def main():
    await manager.start()
    assert "mcp_config_save" in manager.registry.skills
    assert "mcp_config_reload" in manager.registry.skills
    assert "mcp_status" in manager.registry.skills
    assert not sdk_modules(), sdk_modules()
    await manager.stop()

asyncio.run(main())
assert not sdk_modules(), sdk_modules()
"""
    _run_isolated(code, tmp_path)


def test_runtime_skips_mcp_manager_without_enabled_servers(tmp_path):
    code = """
import asyncio
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, sys.argv[1])
os.chdir(sys.argv[2])
os.environ["AGENT_MCP_CONFIG_FILE"] = os.path.join(sys.argv[2], "missing.json")

from agentcore.skills.registry import SkillRegistry
from plugins.agent_runtime.runtime import AgentRuntime

class _Route:
    def __init__(self):
        self.setup_called = False

    def handle_elicitation(self, *args, **kwargs):
        return None

    def setup(self, manager, gate):
        self.setup_called = True

    async def shutdown(self):
        return None

route = _Route()
driver = SimpleNamespace()
runtime = SimpleNamespace(
    services={"mcp_route": route},
    skill_registry=SkillRegistry(),
    driver=driver,
    mcp_manager=None,
    mcp_aclose=None,
    llm=None,
)
asyncio.run(AgentRuntime._start_mcp(runtime))
assert not route.setup_called, "mcp_route should not be configured without enabled servers"
assert runtime.mcp_manager is None and runtime.mcp_aclose is None
assert not hasattr(driver, "_agent_mcp_manager")
assert "agentcore.mcp.manager" not in sys.modules, "MCP manager imported without enabled servers"
"""
    _run_isolated(code, tmp_path)


def test_runtime_starts_mcp_manager_when_a_server_is_enabled(tmp_path):
    code = """
import asyncio
import json
import os
import sys
from types import SimpleNamespace

sys.path.insert(0, sys.argv[1])
os.chdir(sys.argv[2])
config_path = os.path.join(sys.argv[2], "mcp.json")
with open(config_path, "w", encoding="utf-8") as fh:
    json.dump({
        "version": 1,
        "servers": [{
            "id": "blog",
            "name": "Blog",
            "transport": "http",
            "url": "https://example.invalid/mcp",
            "enabled": True,
        }],
    }, fh)
os.environ["AGENT_MCP_CONFIG_FILE"] = config_path

import agentcore.mcp.manager as manager_mod
from agentcore.skills.registry import SkillRegistry
from plugins.agent_runtime.runtime import AgentRuntime

class _FakeManager:
    def __init__(self, configs, registry, gate, drafts, **kwargs):
        self.configs = tuple(configs)
        self.registry = registry
        self.gate = gate
        self.drafts = drafts
        self.kwargs = kwargs
        self.started = False
        self.stopped = False

    async def start(self):
        self.started = True

    async def stop(self):
        self.stopped = True

manager_mod.MCPManager = _FakeManager

class _Route:
    def __init__(self):
        self.setup_called = False
        self.shutdown_called = False

    def handle_elicitation(self, *args, **kwargs):
        return None

    def setup(self, manager, gate):
        self.setup_called = True

    async def shutdown(self):
        self.shutdown_called = True

route = _Route()
driver = SimpleNamespace()
runtime = SimpleNamespace(
    services={"mcp_route": route},
    skill_registry=SkillRegistry(),
    driver=driver,
    mcp_manager=None,
    mcp_aclose=None,
    llm=None,
)
asyncio.run(AgentRuntime._start_mcp(runtime))
manager = runtime.mcp_manager
assert route.setup_called and isinstance(manager, _FakeManager)
assert manager.started and manager.configs[0].id == "blog"
assert driver._agent_mcp_manager is manager
assert driver._agent_mcp_aclose is runtime.mcp_aclose
asyncio.run(runtime.mcp_aclose())
assert manager.stopped and route.shutdown_called
"""
    _run_isolated(code, tmp_path)


def test_plugin_startup_skips_pillow_until_rendering(tmp_path):
    code = """
import os
import sys

sys.path.insert(0, sys.argv[1])
os.chdir(sys.argv[2])
os.environ.update({
    "AGENT_POKE_ENABLED": "0",
    "AGENT_TTS_ENABLED": "0",
    "AGENT_MUSIC_API_URL": "",
    "NAPCAT_HTTP_URL": "",
})

import nonebot
nonebot.init(_env_file=(os.devnull,))
from nonebot import get_driver
get_driver()

import plugins.qq_agent_adapter as pkg
pkg._load_plugin_modules()
from plugins.qq_agent_adapter import image_delivery, pivot_image, text_image

assert hasattr(text_image, "MAX_TEXT_CHARS_HARD")
assert hasattr(pivot_image, "send_pivot_image")
assert hasattr(image_delivery, "deliver_image")
assert hasattr(pkg.poke_route, "render_overview_png")
assert hasattr(pkg.stats_route, "render_cloud_png")
loaded = [m for m in sys.modules if m == "PIL" or m.startswith("PIL.")]
raise SystemExit(f"PIL loaded at startup: {loaded}" if loaded else 0)
"""
    _run_isolated(code, tmp_path)
