from __future__ import annotations

import json

import pytest

from agentcore.mcp.config import MCPConfig, MCPServerConfig, load_config, save_config
from agentcore.mcp.confirm import ConfirmationGate
from agentcore.mcp.drafts import DraftStore
from agentcore.mcp.manager import MCPManager
from agentcore.skills.permissions import PermissionChecker
from agentcore.skills.registry import SkillRegistry


def _manager(tmp_path, monkeypatch):
    path = tmp_path / "mcp-servers.json"
    monkeypatch.setenv("AGENT_MCP_CONFIG_FILE", str(path))
    monkeypatch.setattr(
        "agentcore.mcp.admin_skills.is_superuser", lambda uid: uid == "u1"
    )
    registry = SkillRegistry(PermissionChecker(superusers={"u1"}))
    gate = ConfirmationGate(ttl=10)
    manager = MCPManager(
        [],
        registry,
        gate,
        DraftStore(tmp_path / "drafts"),
        output_root=tmp_path / "workspace",
    )
    return manager, registry, gate, path


@pytest.mark.asyncio
async def test_save_first_server_requires_confirmation_and_hides_token(
    tmp_path, monkeypatch
):
    manager, registry, gate, path = _manager(tmp_path, monkeypatch)
    await manager.start()
    try:
        names = {s["function"]["name"] for s in registry.get_schemas("u1")}
        assert "mcp_config_save" in names
        out = await registry.execute(
            "mcp_config_save",
            user_id="u1",
            server_id="blog",
            url="http://127.0.0.1:8080/mcp",
            token="top-secret",
            enabled=False,
        )
        assert "待确认 MCP 配置变更" in out
        assert "top-secret" not in out
        assert "⚠️ URL 检查" in out
        result = await gate.confirm(user_id="u1", chat_key="p:u1")
        assert "已保存" in result
        cfg = load_config(path)
        assert cfg.by_id("blog") is not None
        assert cfg.by_id("blog").token == "top-secret"
        assert path.stat().st_mode & 0o777 == 0o600

        listed = await registry.execute("mcp_config_list", user_id="u1")
        assert "blog" in listed
        assert "top-secret" not in listed

        out = await registry.execute(
            "mcp_config_save",
            user_id="u1",
            server_id="blog",
            name="Blog 2",
        )
        assert "待确认" in out
        assert "已保存" in await gate.confirm(user_id="u1", chat_key="p:u1")
        cfg = load_config(path).by_id("blog")
        assert cfg.name == "Blog 2"
        assert cfg.token == "top-secret"

        shown = await registry.execute(
            "mcp_config_show", user_id="u1", server_id="blog"
        )
        assert "top-secret" not in shown
        assert json.loads(shown)["token_set"] is True
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_remove_and_enable_server(tmp_path, monkeypatch):
    manager, registry, gate, path = _manager(tmp_path, monkeypatch)
    save_config(
        MCPConfig(
            servers=(
                MCPServerConfig(
                    id="blog",
                    name="Blog",
                    transport="http",
                    url="http://127.0.0.1:8080/mcp",
                    enabled=False,
                ),
            )
        ),
        path,
    )
    await manager.start()
    try:
        out = await registry.execute(
            "mcp_config_enable",
            user_id="u1",
            server_id="blog",
            enabled=True,
        )
        assert "待确认" in out
        assert "已启用" in await gate.confirm(user_id="u1", chat_key="p:u1")
        assert load_config(path).by_id("blog").enabled is True

        out = await registry.execute("mcp_config_reload", user_id="u1")
        assert "已重载" in out

        out = await registry.execute(
            "mcp_config_remove", user_id="u1", server_id="blog"
        )
        assert "待确认" in out
        assert "已删除" in await gate.confirm(user_id="u1", chat_key="p:u1")
        assert load_config(path).by_id("blog") is None
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_stdio_edit_and_non_http_transport_rejected(tmp_path, monkeypatch):
    manager, registry, _gate, path = _manager(tmp_path, monkeypatch)
    save_config(
        MCPConfig(
            servers=(
                MCPServerConfig(
                    id="local",
                    name="Local",
                    transport="stdio",
                    command="python",
                ),
            )
        ),
        path,
    )
    await manager.start()
    try:
        names = {s["function"]["name"] for s in registry.get_schemas("u1")}
        assert "mcp_config_save" in names
        out = await registry.execute(
            "mcp_config_save",
            user_id="u1",
            server_id="local",
            url="http://127.0.0.1:8080/mcp",
        )
        assert "不支持编辑 stdio" in out

        out = await registry.execute(
            "mcp_config_save",
            user_id="u1",
            server_id="new",
            url="http://127.0.0.1:8080/mcp",
            transport="stdio",
        )
        assert "仅支持 http / sse" in out
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_non_superuser_cannot_manage_mcp_config(tmp_path, monkeypatch):
    manager, registry, _gate, _path = _manager(tmp_path, monkeypatch)
    await manager.start()
    try:
        names = {s["function"]["name"] for s in registry.get_schemas("u1")}
        assert "mcp_config_save" in names
        out = await registry.execute(
            "mcp_config_save",
            user_id="u2",
            server_id="blog",
            url="http://127.0.0.1:8080/mcp",
        )
        assert "unknown skill" in out
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_chat_save_reuses_endpoint_change_credential_guard(tmp_path, monkeypatch):
    manager, registry, gate, path = _manager(tmp_path, monkeypatch)
    save_config(
        MCPConfig(
            servers=(
                MCPServerConfig(
                    id="blog",
                    name="Blog",
                    transport="http",
                    url="http://127.0.0.1:8080/mcp",
                    token="old-token",
                    headers={"Authorization": "Bearer old"},
                ),
            )
        ),
        path,
    )
    await manager.start()
    try:
        rejected = await registry.execute(
            "mcp_config_save",
            user_id="u1",
            server_id="blog",
            url="http://127.0.0.1:9090/mcp",
        )
        assert "凭据" in rejected
        assert "old-token" not in rejected
        assert await gate.get(user_id="u1", chat_key="p:u1") is None
        saved = load_config(path).by_id("blog")
        assert saved.url == "http://127.0.0.1:8080/mcp"

        # token 新值不能掩护旧 header
        rejected = await registry.execute(
            "mcp_config_save",
            user_id="u1",
            server_id="blog",
            url="http://127.0.0.1:9090/mcp",
            token="new-token",
        )
        assert "header:Authorization" in rejected
        assert await gate.get(user_id="u1", chat_key="p:u1") is None

        offered = await registry.execute(
            "mcp_config_save",
            user_id="u1",
            server_id="blog",
            url="http://127.0.0.1:9090/mcp",
            token="new-token",
            headers={"Authorization": "Bearer new"},
        )
        assert "待确认" in offered
        result = await gate.confirm(user_id="u1", chat_key="p:u1")
        assert "已保存" in result
        saved = load_config(path).by_id("blog")
        assert saved.url == "http://127.0.0.1:9090/mcp"
        assert saved.token == "new-token"
        assert saved.headers == {"Authorization": "Bearer new"}
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_chat_save_rejects_concurrent_target_change_since_offer(
    tmp_path, monkeypatch
):
    manager, registry, gate, path = _manager(tmp_path, monkeypatch)
    save_config(
        MCPConfig(
            servers=(
                MCPServerConfig(
                    id="blog",
                    name="Blog",
                    transport="http",
                    url="http://127.0.0.1:8080/mcp",
                    token="old-secret",
                ),
            )
        ),
        path,
    )
    await manager.start()
    try:
        offered = await registry.execute(
            "mcp_config_save",
            user_id="u1",
            server_id="blog",
            name="Renamed",
        )
        assert "待确认" in offered
        # 确认期间另一写入者修改了同一 server 的 token
        current = load_config(path)
        from dataclasses import replace

        changed = replace(current.by_id("blog"), token="new-secret")
        save_config(MCPConfig(servers=(changed,)), path)
        result = await gate.confirm(user_id="u1", chat_key="p:u1")
        assert "确认期间" in result
        final = load_config(path).by_id("blog")
        assert final.token == "new-secret"
        assert final.name == "Blog"
    finally:
        await manager.stop()


@pytest.mark.asyncio
async def test_chat_save_merges_unrelated_concurrent_server_changes(
    tmp_path, monkeypatch
):
    manager, registry, gate, path = _manager(tmp_path, monkeypatch)
    save_config(
        MCPConfig(
            servers=(
                MCPServerConfig(
                    id="blog",
                    name="Blog",
                    transport="http",
                    url="http://127.0.0.1:8080/mcp",
                    token="old-secret",
                ),
            )
        ),
        path,
    )
    await manager.start()
    try:
        offered = await registry.execute(
            "mcp_config_save",
            user_id="u1",
            server_id="blog",
            name="Renamed",
        )
        assert "待确认" in offered
        current = load_config(path)
        other = MCPServerConfig(
            id="other",
            name="Other",
            transport="http",
            url="http://127.0.0.1:8081/mcp",
        )
        save_config(MCPConfig(servers=(*current.servers, other)), path)
        result = await gate.confirm(user_id="u1", chat_key="p:u1")
        assert "已保存" in result
        cfg = load_config(path)
        assert cfg.by_id("blog").name == "Renamed"
        assert cfg.by_id("blog").token == "old-secret"
        assert cfg.by_id("other").url == "http://127.0.0.1:8081/mcp"
    finally:
        await manager.stop()
