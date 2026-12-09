from __future__ import annotations

import json
import stat

import pytest

from agentcore.mcp.config import (
    MCPConfigError,
    MCPServerConfig,
    config_path,
    load_config,
    parse_config,
    resolve_env_ref,
    save_config,
)


def test_parse_multi_transport_and_redact(monkeypatch):
    monkeypatch.setenv("BLOG_MCP_TOKEN", "secret-value")
    cfg = parse_config(
        {
            "version": 1,
            "servers": [
                {
                    "id": "blog",
                    "name": "Blog",
                    "transport": "http",
                    "url": "https://blog.xiaji.xin/mcp",
                    "headers": {"Authorization": "env:BLOG_MCP_TOKEN"},
                    "token": "env:BLOG_MCP_TOKEN",
                },
                {
                    "id": "local",
                    "transport": "stdio",
                    "command": "python",
                    "args": ["-m", "example"],
                    "env": {"FOO": "bar"},
                },
            ],
        }
    )
    assert cfg.by_id("blog") is not None
    assert resolve_env_ref(cfg.by_id("blog").token) == "secret-value"
    public = cfg.by_id("blog").public()
    assert "secret-value" not in json.dumps(public)
    assert public["token_set"] is True
    assert public["header_names"] == ["Authorization"]


def test_save_config_is_0600_and_roundtrip(tmp_path):
    path = tmp_path / "state" / "mcp-servers.json"
    cfg = parse_config(
        {
            "servers": [
                {
                    "id": "blog",
                    "transport": "http",
                    "url": "https://blog.xiaji.xin/mcp",
                    "token": "literal-secret",
                }
            ]
        }
    )
    save_config(cfg, path)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert load_config(path).by_id("blog").token == "literal-secret"


def test_missing_config_is_empty(tmp_path):
    assert load_config(tmp_path / "missing.json").servers == ()


def test_config_rejects_symlink(tmp_path):
    target = tmp_path / "target.json"
    target.write_text("{}", encoding="utf-8")
    link = tmp_path / "mcp.json"
    link.symlink_to(target)
    with pytest.raises(MCPConfigError):
        load_config(link)


def test_duplicate_id_and_bad_url_rejected():
    with pytest.raises(MCPConfigError):
        parse_config({"servers": [{"id": "same"}, {"id": "same"}]})
    with pytest.raises(MCPConfigError):
        parse_config({"servers": [{"id": "blog", "url": "file:///tmp/x"}]})


def test_config_path_env_override(monkeypatch, tmp_path):
    monkeypatch.setenv("AGENT_MCP_CONFIG_FILE", str(tmp_path / "mcp.json"))
    assert config_path() == tmp_path / "mcp.json"


def test_server_config_public_never_contains_header_values():
    server = MCPServerConfig(
        id="blog",
        name="Blog",
        transport="http",
        url="https://blog.xiaji.xin/mcp",
        headers={"Authorization": "Bearer abc"},
        token="abc",
    )
    assert "abc" not in json.dumps(server.public())
