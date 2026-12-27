from __future__ import annotations

import json
import stat
import sys
from pathlib import Path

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
    web._confirm_bases.clear()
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


def _expected_state(client, server_id):
    response = client.get(f"{web.PREFIX}/api/settings")
    assert response.status_code == 200, response.text
    server = next(
        (item for item in response.json()["mcp"]["servers"] if item["id"] == server_id),
        None,
    )
    return {
        "expected_exists": server is not None,
        "expected_rev": server["revision"] if server else None,
    }


def _with_expected(client, payload):
    server_id = payload.get("id") or payload.get("server", {}).get("id", "")
    return {**payload, **_expected_state(client, server_id)}


def _save_confirmed(client, payload):
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    payload = _with_expected(client, payload)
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
    assert len(server["revision"]) == 64
    again = client.get(f"{web.PREFIX}/api/settings")
    assert again.json()["mcp"]["servers"][0]["revision"] == server["revision"]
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
        json=_with_expected(client, {"action": "save", "server": changed_endpoint}),
    )
    assert rejected.status_code == 409

    _save_confirmed(client, {"action": "delete", "id": "blog"})
    assert load_config(path).servers == ()
    from agentcore import diagnostics

    assert any(
        event.get("kind") == "config_write" and event.get("key") == "mcp:save:blog"
        for event in diagnostics.recent(50)
    )
    assert "top-secret" not in json.dumps(diagnostics.recent(50), ensure_ascii=False)
    assert "header-secret" not in json.dumps(diagnostics.recent(50), ensure_ascii=False)


def test_mcp_save_rejects_invalid_server(monkeypatch):
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    response = client.post(
        f"{web.PREFIX}/api/settings/mcp/servers",
        json={"action": "save", "server": {"id": "bad", "url": "file:///tmp/x"}},
    )
    assert response.status_code == 422


class _FakeProbe:
    instances = []

    def __init__(self, configs, *_args, **_kwargs):
        self.config = configs[0]
        self.started = False
        self.stopped = False
        self.__class__.instances.append(self)

    async def start(self):
        self.started = True

    async def wait_ready(self, timeout):
        return None

    def public_status(self):
        return [{"connected": True, "tools": 1, "resources": 0, "prompts": 0}]

    async def stop(self):
        self.stopped = True


def _fake_probe(monkeypatch):
    _FakeProbe.instances = []
    monkeypatch.setattr("agentcore.mcp.manager.MCPManager", _FakeProbe)
    return _FakeProbe.instances


def test_mcp_test_requires_confirmation_before_probe_and_audits(monkeypatch):
    probes = _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    payload = _with_expected(
        client,
        {
            "action": "test",
            "server": {
                "id": "blog",
                "transport": "http",
                "url": "https://example.com/mcp",
            },
        },
    )
    first = client.post(url, json=payload)
    assert first.status_code == 200
    assert first.json()["need_confirm"] is True
    assert probes == []
    from agentcore import diagnostics

    assert not any(
        event.get("mode") == "mcp-server-test" for event in diagnostics.recent(50)
    )
    confirmed = client.post(
        url,
        json={
            **payload,
            "confirm_token": first.json()["confirm_token"],
            "confirm_nonce": first.json()["confirm_nonce"],
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert len(probes) == 1 and probes[0].started and probes[0].stopped
    events = diagnostics.recent(10)
    assert any(
        e.get("mode") == "mcp-server-test" and e.get("confirm_nonce") for e in events
    )
    replay = client.post(
        url,
        json={
            **payload,
            "confirm_token": first.json()["confirm_token"],
            "confirm_nonce": first.json()["confirm_nonce"],
        },
    )
    assert replay.status_code == 400
    assert len(probes) == 1


@pytest.mark.parametrize(
    "clear",
    [
        {"token": ""},
        {"clear_token": True},
        {"headers": {"Authorization": ""}},
        {"clear_headers": True},
    ],
)
def test_mcp_endpoint_change_rejects_empty_or_cleared_credentials(monkeypatch, clear):
    probes = _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "blog",
                "transport": "http",
                "url": "https://example.com/mcp",
                "token": "old-secret-value",
            },
        },
    )
    changed = {
        "id": "blog",
        "transport": "http",
        "url": "https://other.example/mcp",
        **clear,
    }
    rejected = client.post(
        url, json=_with_expected(client, {"action": "test", "server": changed})
    )
    assert rejected.status_code == 409
    assert "old-secret-value" not in rejected.text
    assert probes == []
    assert (
        client.post(
            url,
            json=_with_expected(client, {"action": "save", "server": changed}),
        ).status_code
        == 409
    )


def test_mcp_endpoint_change_rejects_empty_authorization_header(monkeypatch):
    probes = _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "blog",
                "transport": "http",
                "url": "https://example.com/mcp",
                "headers": {"Authorization": "".join(("old", "-header-", "value"))},
            },
        },
    )
    changed = {
        "id": "blog",
        "transport": "http",
        "url": "https://other.example/mcp",
        "headers": {"aUtHoRiZaTiOn": ""},
    }
    rejected = client.post(
        url, json=_with_expected(client, {"action": "test", "server": changed})
    )
    assert rejected.status_code == 409
    assert probes == []


@pytest.mark.parametrize(
    "header", ["Authorization", "X-API-Key", "Cookie", "X-Custom-Api-Key"]
)
def test_mcp_endpoint_change_accepts_new_non_authorization_credential(
    monkeypatch, header
):
    probes = _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "blog",
                "transport": "http",
                "url": "https://example.com/mcp",
                "headers": {header: "old-header-value"},
            },
        },
    )
    changed = {
        "id": "blog",
        "transport": "http",
        "url": "https://other.example/mcp",
        "headers": {header: "new-header-value"},
    }
    assert (
        client.post(
            url,
            json=_with_expected(client, {"action": "save", "server": changed}),
        ).status_code
        == 200
    )
    payload = _with_expected(client, {"action": "test", "server": changed})
    first = client.post(url, json=payload)
    assert first.status_code == 200 and first.json()["need_confirm"] is True
    assert probes == []
    confirmed = client.post(
        url,
        json={
            **payload,
            "confirm_token": first.json()["confirm_token"],
            "confirm_nonce": first.json()["confirm_nonce"],
        },
    )
    assert confirmed.status_code == 200
    assert probes[0].config.headers[header] == "new-header-value"
    assert "new-header-value" not in confirmed.text


def test_mcp_stdio_test_default_denied_and_opt_in_confirmed(monkeypatch):
    probes = _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    server = {"id": "local", "transport": "stdio", "command": "no-such-command"}
    payload = _with_expected(client, {"action": "test", "server": server})
    denied = client.post(url, json=payload)
    assert denied.status_code == 403
    assert probes == []
    payload["allow_stdio_test"] = True
    first = client.post(url, json=payload)
    assert first.status_code == 200 and first.json()["need_confirm"] is True
    assert probes == []
    confirmed = client.post(
        url,
        json={
            **payload,
            "confirm_token": first.json()["confirm_token"],
            "confirm_nonce": first.json()["confirm_nonce"],
        },
    )
    assert confirmed.status_code == 200
    assert len(probes) == 1


def test_mcp_save_rejects_stale_confirmation_after_concurrent_write(monkeypatch):
    _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    first_payload = {
        "action": "save",
        "expected_exists": False,
        "expected_rev": None,
        "server": {
            "id": "a",
            "transport": "http",
            "url": "https://a.example/mcp",
            "name": "stale name",
        },
    }
    first = client.post(url, json=first_payload)
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "a",
                "transport": "http",
                "url": "https://a.example/mcp",
                "name": "fresh name",
            },
        },
    )
    stale = client.post(
        url,
        json={
            **first_payload,
            "confirm_token": first.json()["confirm_token"],
            "confirm_nonce": first.json()["confirm_nonce"],
        },
    )
    assert stale.status_code == 409
    assert [s.name for s in load_config().servers] == ["fresh name"]


def test_mcp_save_rejects_stale_revision_before_confirm(monkeypatch):
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    server = {"id": "a", "url": "https://a.example/mcp", "name": "old"}
    _save_confirmed(client, {"action": "save", "server": server})
    stale = _with_expected(
        client,
        {"action": "save", "server": {**server, "name": "stale edit"}},
    )
    server["name"] = "fresh"
    _save_confirmed(client, {"action": "save", "server": server})
    rejected = client.post(url, json=stale)
    assert rejected.status_code == 409
    assert rejected.json()["detail"] == "mcp_stale_revision"
    assert load_config().by_id("a").name == "fresh"


@pytest.mark.parametrize("action", ["save", "delete", "test"])
def test_mcp_expected_exists_mismatch_is_rejected(monkeypatch, action):
    probes = _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    server = {"id": "a", "url": "https://a.example/mcp"}
    _save_confirmed(client, {"action": "save", "server": server})
    payload = {"action": action, "expected_exists": False, "expected_rev": None}
    if action == "save":
        payload["server"] = server
    else:
        payload["id"] = "a"
    rejected = client.post(url, json=payload)
    assert rejected.status_code == 409
    assert rejected.json()["detail"] == "mcp_expected_state_mismatch"
    assert probes == []
    assert load_config().by_id("a") is not None


def test_mcp_create_cannot_claim_an_existing_revision(monkeypatch):
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {"action": "save", "server": {"id": "a", "url": "https://a.example/mcp"}},
    )
    expected = _expected_state(client, "a")
    rejected = client.post(
        url,
        json={
            "action": "save",
            "expected_exists": True,
            "expected_rev": expected["expected_rev"],
            "server": {"id": "b", "url": "https://b.example/mcp", "name": "create"},
        },
    )
    assert rejected.status_code == 409
    assert rejected.json()["detail"] == "mcp_expected_state_mismatch"
    assert load_config().by_id("a").name == "a"
    assert load_config().by_id("b") is None


@pytest.mark.parametrize("action", ["delete", "test"])
def test_mcp_delete_and_test_reject_change_after_confirm(monkeypatch, action):
    probes = _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    server = {"id": "a", "url": "https://a.example/mcp", "name": "before"}
    _save_confirmed(client, {"action": "save", "server": server})
    payload = _with_expected(client, {"action": action, "id": "a"})
    first = client.post(url, json=payload)
    assert first.status_code == 200 and first.json()["need_confirm"] is True
    server["name"] = "after"
    _save_confirmed(client, {"action": "save", "server": server})
    rejected = client.post(
        url,
        json={
            **payload,
            "confirm_token": first.json()["confirm_token"],
            "confirm_nonce": first.json()["confirm_nonce"],
        },
    )
    assert rejected.status_code == 409
    assert rejected.json()["detail"] == "mcp_stale_revision"
    assert load_config().by_id("a").name == "after"
    assert probes == []


def test_mcp_full_snapshot_can_toggle_enabled_with_revision(monkeypatch):
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    server = {"id": "a", "url": "https://a.example/mcp", "enabled": True}
    _save_confirmed(client, {"action": "save", "server": server})
    _save_confirmed(
        client,
        {"action": "save", "server": {**server, "enabled": False}},
    )
    assert load_config().by_id("a").enabled is False


@pytest.mark.parametrize(
    "replacement",
    [
        {"token": "new-token"},
        {"headers": {"Authorization": "new-header"}},
    ],
)
def test_mcp_endpoint_change_requires_each_secret_channel(monkeypatch, replacement):
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "blog",
                "url": "https://example.com/mcp",
                "token": "old-token",
                "headers": {"Authorization": "old-header"},
            },
        },
    )
    changed = {
        "id": "blog",
        "url": "https://other.example/mcp",
        **replacement,
    }
    for action in ("save", "test"):
        rejected = client.post(
            url,
            json=_with_expected(client, {"action": action, "server": changed}),
        )
        assert rejected.status_code == 409
        assert rejected.json()["detail"] == (
            "mcp_credentials_required_for_endpoint_change"
        )


@pytest.mark.parametrize(
    "replacement",
    [
        {"token": "new-token", "clear_headers": True},
        {"headers": {"Authorization": "new-header"}, "clear_token": True},
        {"token": "new-token", "headers": {"Authorization": "new-header"}},
        {"clear_token": True, "clear_headers": True},
    ],
)
def test_mcp_endpoint_change_accepts_per_channel_replacement(monkeypatch, replacement):
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "blog",
                "url": "https://example.com/mcp",
                "token": "old-token",
                "headers": {"Authorization": "old-header"},
            },
        },
    )
    server = {"id": "blog", "url": "https://other.example/mcp"}
    clear = {}
    for key, value in replacement.items():
        if key in {"token", "headers", "env"}:
            server[key] = value
        else:
            clear[key] = value
    _save_confirmed(client, {"action": "save", "server": server, **clear})
    saved = load_config().by_id("blog")
    assert saved.token == replacement.get("token", "")
    assert saved.headers == replacement.get("headers", {})


def test_mcp_endpoint_change_rejects_partial_sensitive_header_replacement(monkeypatch):
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "blog",
                "url": "https://example.com/mcp",
                "headers": {
                    "Authorization": "old-auth",
                    "X-API-Key": "old-api-key",
                },
            },
        },
    )
    changed = {
        "id": "blog",
        "url": "https://other.example/mcp",
        "headers": {"Authorization": "new-auth"},
    }
    rejected = client.post(
        url, json=_with_expected(client, {"action": "save", "server": changed})
    )
    assert rejected.status_code == 409
    assert load_config().by_id("blog").headers["X-API-Key"] == "old-api-key"


def test_mcp_endpoint_change_checks_existing_env_channel(monkeypatch):
    probes = _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "local",
                "transport": "stdio",
                "command": "no-such-command",
                "env": {"MCP_TOKEN": "old-env-secret"},
            },
        },
    )
    changed = {
        "id": "local",
        "transport": "http",
        "url": "https://other.example/mcp",
        "token": "new-token",
    }
    rejected = client.post(
        url, json=_with_expected(client, {"action": "test", "server": changed})
    )
    assert rejected.status_code == 409
    assert probes == []
    accepted = client.post(
        url,
        json=_with_expected(
            client,
            {"action": "test", "server": changed, "clear_env": True},
        ),
    )
    assert accepted.status_code == 200 and accepted.json()["need_confirm"] is True


def test_mcp_backup_names_are_unique(monkeypatch, tmp_path):
    _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    _save_confirmed(
        client,
        {"action": "save", "server": {"id": "a", "url": "https://a.example/mcp"}},
    )
    monkeypatch.setattr(web.time, "strftime", lambda *_a: "20261214-000000")
    saved = _save_confirmed(
        client,
        {
            "action": "save",
            "server": {"id": "a", "url": "https://a.example/mcp", "name": "A2"},
        },
    )[1]
    assert saved["backup"] is not None
    assert (tmp_path / "backups" / saved["backup"]).exists()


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
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    payload = _with_expected(client, {"action": "test", "id": "local"})
    denied = client.post(url, json=payload)
    assert denied.status_code == 403
    payload["allow_stdio_test"] = True
    first = client.post(url, json=payload)
    assert first.status_code == 200 and first.json()["need_confirm"] is True
    response = client.post(
        url,
        json={
            **payload,
            "confirm_token": first.json()["confirm_token"],
            "confirm_nonce": first.json()["confirm_nonce"],
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["ok"] is True
    assert "tools=1" in response.json()["detail"]


@pytest.mark.parametrize(
    "header", ["X-Auth", "X-Access-Key", "X-Key", "X-Signature", "X-Amz-Signature"]
)
def test_mcp_endpoint_change_requires_all_old_nonempty_headers(monkeypatch, header):
    probes = _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "blog",
                "transport": "http",
                "url": "https://example.com/mcp",
                "headers": {header: "old-header-value"},
            },
        },
    )
    changed = {"id": "blog", "transport": "http", "url": "https://other.example/mcp"}
    for action in ("save", "test"):
        rejected = client.post(
            url, json=_with_expected(client, {"action": action, "server": changed})
        )
        assert rejected.status_code == 409
        assert rejected.json()["detail"] == (
            "mcp_credentials_required_for_endpoint_change"
        )
    # 只换其中一个旧 header、漏掉其余也不允许
    saved = _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                **changed,
                "headers": {header.lower(): "new-header-value"},
            },
        },
    )[1]
    assert saved["servers"][0]["header_names"] == [header.lower()]
    assert load_config().by_id("blog").headers == {header.lower(): "new-header-value"}
    assert probes == []


def test_mcp_endpoint_alias_save_and_guard_compat(monkeypatch):
    _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "legacy",
                "transport": "http",
                "endpoint": "https://example.com/mcp",
                "token": "old-token",
            },
        },
    )
    loaded = load_config().by_id("legacy")
    assert loaded.url == "https://example.com/mcp"
    rejected = client.post(
        url,
        json=_with_expected(
            client,
            {
                "action": "save",
                "server": {
                    "id": "legacy",
                    "transport": "http",
                    "endpoint": "https://other.example/mcp",
                },
            },
        ),
    )
    assert rejected.status_code == 409
    saved = _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "legacy",
                "transport": "http",
                "endpoint": "https://other.example/mcp",
                "token": "new-token",
            },
        },
    )[1]
    assert saved["servers"][0]["endpoint"] == "https://other.example/mcp"
    assert load_config().by_id("legacy").url == "https://other.example/mcp"


def test_mcp_test_probe_uses_isolated_drafts_and_releases_lock(monkeypatch):
    from agentcore.mcp import drafts

    roots = []
    original_init = drafts.DraftStore.__init__

    def spy_init(self, root="data/state/mcp-drafts", **kwargs):
        roots.append(str(root))
        original_init(self, root, **kwargs)

    monkeypatch.setattr(drafts.DraftStore, "__init__", spy_init)

    class TrackingLock:
        def __init__(self):
            self.depth = 0

        async def __aenter__(self):
            self.depth += 1
            return self

        async def __aexit__(self, *_args):
            self.depth -= 1

    lock = TrackingLock()
    monkeypatch.setattr(web, "_write_lock", lock)
    probes = _fake_probe(monkeypatch)
    probe_lock_depth = []
    probe_timeouts = []

    async def fake_wait_ready(self, timeout):
        probe_lock_depth.append(lock.depth)
        probe_timeouts.append(timeout)
        return None

    monkeypatch.setattr(_FakeProbe, "wait_ready", fake_wait_ready)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "a",
                "transport": "http",
                "url": "https://a.example/mcp",
                "connect_timeout": 120,
            },
        },
    )
    payload = _with_expected(client, {"action": "test", "id": "a"})
    first = client.post(url, json=payload)
    confirmed = client.post(
        url,
        json={
            **payload,
            "confirm_token": first.json()["confirm_token"],
            "confirm_nonce": first.json()["confirm_nonce"],
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert len(probes) == 1
    assert roots and all("mcp-probe-" in root for root in roots)
    assert all(not Path(root).exists() for root in roots)
    assert probe_lock_depth == [0]
    assert probe_timeouts and probe_timeouts[0] <= 15


def test_mcp_test_probes_disabled_server_with_enabled_copy_without_persisting(
    monkeypatch,
):
    probes = _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "a",
                "transport": "http",
                "url": "https://a.example/mcp",
                "enabled": False,
            },
        },
    )
    payload = _with_expected(client, {"action": "test", "id": "a"})
    first = client.post(url, json=payload)
    confirmed = client.post(
        url,
        json={
            **payload,
            "confirm_token": first.json()["confirm_token"],
            "confirm_nonce": first.json()["confirm_nonce"],
        },
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["ok"] is True
    assert confirmed.json()["status"]["enabled"] is False
    assert len(probes) == 1 and probes[0].config.enabled is True
    saved = load_config().by_id("a")
    assert saved is not None and saved.enabled is False


def test_mcp_transport_switch_normalizes_preview_response_and_disk(monkeypatch):
    _fake_probe(monkeypatch)
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    url = f"{web.PREFIX}/api/settings/mcp/servers"
    _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "blog",
                "transport": "http",
                "url": "https://example.com/mcp",
                "token": "old-token",
                "headers": {"Authorization": "Bearer old"},
            },
        },
    )
    payload = _with_expected(
        client,
        {
            "action": "save",
            "server": {
                "id": "blog",
                "transport": "stdio",
                "command": "python",
                "args": ["--flag", "", " two words ", "line1\nline2"],
                "env": {"LEGACY_SECRET": "value"},
            },
        },
    )
    first = client.post(url, json=payload)
    assert first.status_code == 200 and first.json()["need_confirm"] is True
    preview = first.json()["preview"]
    assert preview["transport"] == "stdio"
    assert preview["token_set"] is False and preview["header_names"] == []
    assert (
        preview["command"] == "python" and preview["args"] == payload["server"]["args"]
    )
    saved = client.post(
        url,
        json={
            **payload,
            "confirm_token": first.json()["confirm_token"],
            "confirm_nonce": first.json()["confirm_nonce"],
        },
    )
    assert saved.status_code == 200, saved.text
    server_view = saved.json()["servers"][0]
    assert server_view["token_set"] is False and server_view["header_names"] == []
    disk = load_config().by_id("blog")
    assert disk.transport == "stdio" and disk.url == "" and disk.token == ""
    assert disk.headers == {} and disk.args == tuple(payload["server"]["args"])

    back = _save_confirmed(
        client,
        {
            "action": "save",
            "server": {
                "id": "blog",
                "transport": "http",
                "url": "https://new.example/mcp",
                "token": "new-token",
            },
            "clear_env": True,
        },
    )
    preview2, saved2 = back
    assert preview2["preview"]["transport"] == "http"
    assert preview2["preview"]["command"] == "" and preview2["preview"]["args"] == []
    assert preview2["preview"]["env_names"] == []
    view2 = saved2["servers"][0]
    assert view2["command"] == "" and view2["args"] == [] and view2["env_names"] == []
    disk2 = load_config().by_id("blog")
    assert disk2.transport == "http" and disk2.url == "https://new.example/mcp"
    assert disk2.command == "" and disk2.args == () and disk2.env == {}


def test_mcp_http_legacy_env_shown_and_guarded_on_endpoint_change(
    monkeypatch, tmp_path
):
    path = tmp_path / "mcp-servers.json"
    path.write_text(
        json.dumps(
            {
                "version": 1,
                "servers": [
                    {
                        "id": "legacy",
                        "transport": "http",
                        "url": "https://old.example/mcp",
                        "env": {"LEGACY_SECRET": "old-env"},
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    settings_resp = client.get(f"{web.PREFIX}/api/settings")
    server = settings_resp.json()["mcp"]["servers"][0]
    assert server["env_names"] == ["LEGACY_SECRET"]

    url = f"{web.PREFIX}/api/settings/mcp/servers"
    changed = {
        "id": "legacy",
        "transport": "http",
        "url": "https://new.example/mcp",
    }
    rejected = client.post(
        url, json=_with_expected(client, {"action": "save", "server": changed})
    )
    assert rejected.status_code == 409
    preview, saved = _save_confirmed(
        client,
        {"action": "save", "server": changed, "clear_env": True},
    )
    assert preview["preview"]["env_names"] == []
    assert saved["servers"][0]["env_names"] == []
    assert load_config().by_id("legacy").env == {}


@pytest.mark.parametrize("body", [[], None, "string", 42])
def test_mcp_route_rejects_non_object_json_with_422(monkeypatch, body):
    app = _mount(monkeypatch, write=True)
    client = _client(app)
    response = client.post(
        f"{web.PREFIX}/api/settings/mcp/servers",
        content=json.dumps(body),
        headers={"content-type": "application/json"},
    )
    assert response.status_code == 422
    assert response.json()["detail"] == "not_an_object"
