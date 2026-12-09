from __future__ import annotations

import json
import stat
import sys

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from agentcore.mcp.config import load_config
from plugins.qq_agent_adapter import web


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch, tmp_path):
    for key in (
        "AGENT_WEB_TOKEN",
        "AGENT_WEB_WRITE",
        "AGENT_WEB_ALLOW_CIDRS",
        "AGENT_MCP_CONFIG_FILE",
        "AGENT_WEB_BACKUP_DIR",
    ):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("AGENT_MCP_CONFIG_FILE", str(tmp_path / "mcp-servers.json"))
    monkeypatch.setenv("AGENT_WEB_BACKUP_DIR", str(tmp_path / "backups"))
    web._sessions.clear()
    web._used_confirms.clear()
    from agentcore import diagnostics

    diagnostics._events.clear()


def _mount(monkeypatch, *, write: bool = False):
    monkeypatch.setenv("AGENT_WEB_TOKEN", "t0ken")
    if write:
        monkeypatch.setenv("AGENT_WEB_WRITE", "1")
        monkeypatch.setenv("AGENT_WEB_ALLOW_CIDRS", "10.0.0.0/8")
    app = FastAPI()
    assert web.mount_web(app) is True
    return app


def _login(app):
    raw = TestClient(
        app,
        headers={"Authorization": "Bearer t0ken"},
        client=("10.1.2.3", 5000),
    )
    response = raw.post(f"{web.PREFIX}/api/login", json={"totp_code": ""})
    if response.status_code == 401 and response.json().get("detail") == "totp_required":
        from agentcore import totp

        code = totp.current_code(totp.load_or_create_secret())
        response = raw.post(f"{web.PREFIX}/api/login", json={"totp_code": code})
    assert response.status_code == 200, response.text
    return response.json()["session"]


def _client(app):
    return TestClient(
        app,
        headers={"Authorization": f"Bearer {_login(app)}"},
        client=("10.1.2.3", 5000),
    )


def _save_confirmed(client, payload):
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    first = client.post(url, json=payload)
    assert first.status_code == 200, first.text
    preview = first.json()
    assert preview["need_confirm"] is True
    second = client.post(
        url,
        json={
            **payload,
            "confirm_token": preview["confirm_token"],
            "confirm_nonce": preview["confirm_nonce"],
        },
    )
    assert second.status_code == 200, second.text
    return preview, second.json()


def test_mcp_tab_and_panel_are_wired():
    assert 'id="mcpView"' in web._PAGE
    assert 'data-mcp-action="edit"' in web._PAGE
    assert "api/settings/mcp/servers" in web._PAGE
    assert "bindMcpPanelActions();" in web._PAGE


def test_settings_mcp_redacts_secrets(monkeypatch, tmp_path):
    path = tmp_path / "mcp-servers.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "servers": [
                    {
                        "id": "blog",
                        "name": "Blog",
                        "transport": "http",
                        "url": "https://example.com/mcp",
                        "token": "top-secret",
                        "headers": {"X-Key": "header-secret"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    app = _mount(monkeypatch)
    client = _client(app)
    response = client.get(f"{web.PREFIX}/api/settings")
    assert response.status_code == 200
    server = response.json()["mcp"]["servers"][0]
    assert server["token_set"] is True
    assert server["endpoint"] == "https://example.com/mcp"
    assert "top-secret" not in response.text
    assert "header-secret" not in response.text


def test_mcp_write_route_absent_when_read_only(monkeypatch):
    app = _mount(monkeypatch)
    client = _client(app)
    response = client.post(
        f"{web.PREFIX}/api/settings/mcp/servers",
        json={"action": "delete", "id": "blog"},
    )
    assert response.status_code == 404


def test_mcp_save_edit_delete_confirm_backup_and_audit(monkeypatch, tmp_path):
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    server = {
        "id": "blog",
        "name": "Blog",
        "transport": "http",
        "url": "https://example.com/mcp",
        "token": "top-secret",
        "headers": {"X-Key": "header-secret"},
        "enabled": True,
    }
    preview, saved = _save_confirmed(client, {"action": "save", "server": server})
    assert "top-secret" not in json.dumps(preview)
    assert saved["restart_required"] is True
    path = tmp_path / "mcp-servers.json"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_config(path).by_id("blog").token == "top-secret"

    edited = dict(server)
    edited["name"] = "Blog renamed"
    edited["token"] = ""
    _save_confirmed(client, {"action": "save", "server": edited})
    assert load_config(path).by_id("blog").token == "top-secret"
    backups = list((tmp_path / "backups").glob("mcp-servers-*.json"))
    assert backups
    assert stat.S_IMODE(backups[0].stat().st_mode) == 0o600

    changed_endpoint = dict(edited)
    changed_endpoint["url"] = "https://other.example/mcp"
    rejected = client.post(
        f"{web.PREFIX}/api/settings/mcp/servers",
        json={"action": "save", "server": changed_endpoint},
    )
    assert rejected.status_code == 409

    _save_confirmed(client, {"action": "delete", "id": "blog"})
    assert load_config(path).servers == ()
    from agentcore import diagnostics

    assert any(
        event.get("kind") == "config_write" and event.get("key") == "mcp:save:blog"
        for event in diagnostics.recent(50)
    )


def test_mcp_save_rejects_invalid_server(monkeypatch):
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    response = client.post(
        f"{web.PREFIX}/api/settings/mcp/servers",
        json={"action": "save", "server": {"id": "bad", "url": "file:///tmp/x"}},
    )
    assert response.status_code == 422


def test_mcp_test_connection_with_stdio(monkeypatch, tmp_path):
    server_script = tmp_path / "server.py"
    server_script.write_text(
        """
from mcp.server.mcpserver import MCPServer
server = MCPServer("web-test")
@server.tool()
def ping() -> str:
    return "pong"
if __name__ == "__main__":
    server.run(transport="stdio")
""",
        encoding="utf-8",
    )
    cfg = {
        "version": 1,
        "servers": [
            {
                "id": "local",
                "name": "Local",
                "transport": "stdio",
                "command": sys.executable,
                "args": [str(server_script)],
            }
        ],
    }
    save_config_from_dict = cfg
    path = tmp_path / "mcp-servers.json"
    path.write_text(json.dumps(save_config_from_dict), encoding="utf-8")
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    response = client.post(
        f"{web.PREFIX}/api/settings/mcp/servers",
        json={"action": "test", "id": "local"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert "tools=1" in response.json()["detail"]
