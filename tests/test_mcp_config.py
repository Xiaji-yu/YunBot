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


def test_endpoint_alias_and_transport_normalization():
    from agentcore.mcp.config import validate_server

    http = validate_server(
        {
            "id": "legacy",
            "transport": "http",
            "endpoint": "https://example.com/mcp",
            "command": "should-drop",
            "args": ["x"],
            "env": {"SHOULD_DROP": "1"},
            "cwd": "/tmp",
        }
    )
    assert http.url == "https://example.com/mcp"
    assert http.command == "" and http.args == () and http.env == {} and http.cwd == ""
    # url 优先于 endpoint
    both = validate_server(
        {
            "id": "both",
            "transport": "http",
            "url": "https://primary.example/mcp",
            "endpoint": "https://ignored.example/mcp",
        }
    )
    assert both.url == "https://primary.example/mcp"

    stdio = validate_server(
        {
            "id": "local",
            "transport": "stdio",
            "command": "python",
            "args": ["--flag", "", " two words ", "line1\nline2"],
            "url": "https://drop.example/mcp",
            "headers": {"Authorization": "Bearer old"},
            "token": "old-token",
        }
    )
    assert stdio.url == "" and stdio.headers == {} and stdio.token == ""
    assert stdio.args == ("--flag", "", " two words ", "line1\nline2")


def test_revision_is_keyed_hmac_and_changes_for_every_field(monkeypatch):
    import dataclasses
    import hashlib
    import json

    from agentcore.mcp.config import validate_server

    monkeypatch.delenv("AGENT_MCP_REVISION_KEY", raising=False)
    base = validate_server(
        {
            "id": "blog",
            "name": "Blog",
            "transport": "http",
            "url": "https://example.com/mcp",
            "token": "hunter2",
            "headers": {"Authorization": "Bearer header-secret"},
        }
    )
    rev = base.revision()
    assert len(rev) == 64 and base.revision() == rev
    unkeyed = hashlib.sha256(
        json.dumps(
            base.to_dict(), sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    assert rev != unkeyed

    mutations = [
        {"id": "blog2"},
        {"name": "Blog 2"},
        {"transport": "stdio", "command": "python"},
        {"enabled": False},
        {"url": "https://other.example/mcp"},
        {"headers": {"Authorization": "Bearer other-secret"}},
        {"headers": {"X-Extra": "value"}},
        {"token": "hunter3"},
        {"command": "python"},
        {"args": ("--x",)},
        {"env": {"FOO": "bar"}},
        {"cwd": "/tmp"},
        {"connect_timeout": 11.0},
        {"read_timeout": 121.0},
        {"reconnect_initial": 2.0},
        {"reconnect_max": 61.0},
        {"allowed_roots": ("/workspace",)},
        {"sampling_enabled": False},
        {"elicitation_enabled": False},
    ]
    for change in mutations:
        changed = dataclasses.replace(base, **change)
        assert changed.revision() != rev, change

    monkeypatch.setenv("AGENT_MCP_REVISION_KEY", "key-one")
    first = base.revision()
    monkeypatch.setenv("AGENT_MCP_REVISION_KEY", "key-two")
    second = base.revision()
    assert first != second != rev
    # 无法用公开的无密钥摘要或字典候选离线复现
    assert first != unkeyed


def test_dangling_symlink_config_is_rejected(tmp_path, symlinks_supported):
    link = tmp_path / "mcp.json"
    link.symlink_to(tmp_path / "missing-target.json")
    with pytest.raises(MCPConfigError):
        load_config(link)


def test_save_config_without_fchmod_or_o_nofollow_and_cleanup(monkeypatch, tmp_path):
    import os

    from agentcore.mcp import config as config_mod

    monkeypatch.delattr(os, "fchmod", raising=False)
    monkeypatch.delattr(os, "O_NOFOLLOW", raising=False)
    path = tmp_path / "mcp.json"
    cfg = parse_config({"servers": [{"id": "blog", "url": "https://example.com/mcp"}]})
    save_config(cfg, path)
    assert load_config(path).by_id("blog").url == "https://example.com/mcp"

    def boom(*_args, **_kwargs):
        raise OSError("disk full")

    monkeypatch.setattr(config_mod.json, "dump", boom)
    with pytest.raises(OSError):
        save_config(cfg, path)
    assert not list(tmp_path.glob(".*.part"))
