"""web routes mcp 路由实现。

路由通过 ``ctx`` 延迟访问 web 门面，保留运行时 monkeypatch 语义；
本模块不反向 import web，避免循环导入。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from pathlib import Path

from agentcore.personas.backup import atomic_copy_0600
from plugins.qq_agent_adapter.web_common import (
    Depends,
    HTTPException,
    JSONResponse,
    Request,
)


def mount(app, _auth, ctx) -> None:
    """MCP server 配置：保存 / 删除 / 测试连接（凭据只写不回显）。"""

    sensitive_headers = {
        "authorization",
        "proxy-authorization",
        "x-api-key",
        "api-key",
        "apikey",
        "cookie",
        "set-cookie",
        "x-auth-token",
        "x-access-token",
        "x-session-token",
        "x-secret-key",
        "x-amz-security-token",
        "x-goog-api-key",
        "x-api-token",
        "x-token",
        "x-functions-key",
        "x-csrf-token",
        "x-xsrf-token",
        "authentication",
    }

    def _is_sensitive_header(key) -> bool:
        name = str(key).lower()
        normalized = re.sub(r"[^a-z0-9]", "", name)
        return name in sensitive_headers or normalized.endswith(
            ("token", "secret", "password", "apikey", "authorization", "cookie")
        )

    @app.post(
        f"{ctx.PREFIX}/api/settings/mcp/servers",
        dependencies=[Depends(_auth)],
    )
    async def _mcp_servers(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        action = str(payload.get("action") or "save").strip().lower()
        if action not in {"test", "save", "delete"}:
            raise HTTPException(status_code=422, detail="unknown_action")
        from agentcore.mcp.config import (
            MCPConfig,
            MCPConfigError,
            config_path,
            load_config,
            save_config,
            validate_server,
        )

        def _new_credentials(raw: dict) -> bool:
            if isinstance(raw.get("token"), str) and raw["token"].strip():
                return True
            headers = raw.get("headers")
            return isinstance(headers, dict) and any(
                _is_sensitive_header(key) and isinstance(value, str) and value.strip()
                for key, value in headers.items()
            )

        def _ensure_endpoint_credentials(raw: dict, existing, merged: dict) -> None:
            if existing is None:
                return
            transport = str(merged.get("transport") or existing.transport)
            endpoint = str(
                merged.get("url") or merged.get("endpoint") or existing.url
            ).strip()
            if transport not in {"http", "sse"} or endpoint == existing.url:
                return
            has_credentials = bool(str(existing.token or "").strip()) or any(
                _is_sensitive_header(key) and str(value or "").strip()
                for key, value in existing.headers.items()
            )
            # 空 Authorization / clear_token / clear_headers 都不是新凭据，
            # 绝不能让旧 secret 跟到新端点。
            explicit = _new_credentials(raw)
            if has_credentials and not explicit:
                raise HTTPException(
                    status_code=409,
                    detail="mcp_credentials_required_for_endpoint_change",
                )

        def _merge_secrets(raw: dict, existing) -> dict:
            merged = dict(raw)
            if existing is None:
                return merged
            token = merged.get("token")
            if token is None or (isinstance(token, str) and not token.strip()):
                merged["token"] = "" if payload.get("clear_token") else existing.token
            if payload.get("clear_headers"):
                merged["headers"] = {}
            elif "headers" not in merged:
                merged["headers"] = dict(existing.headers)
            elif isinstance(merged.get("headers"), dict):
                headers = dict(merged["headers"])
                old_headers = {str(k).lower(): v for k, v in existing.headers.items()}
                for key, value in list(headers.items()):
                    if value == "" and str(key).lower() in old_headers:
                        headers[key] = old_headers[str(key).lower()]
                merged["headers"] = headers
            if payload.get("clear_env"):
                merged["env"] = {}
            elif "env" not in merged:
                merged["env"] = dict(existing.env)
            elif isinstance(merged.get("env"), dict):
                env = dict(merged["env"])
                for key, value in list(env.items()):
                    if value == "" and key in existing.env:
                        env[key] = existing.env[key]
                merged["env"] = env
            return merged

        def _confirm_value(server) -> str:
            data = server.to_dict()

            def digest(value) -> str:
                text = str(value or "")
                return hashlib.sha256(text.encode("utf-8")).hexdigest() if text else ""

            # 用不可逆摘要绑定确切的凭据值，防止确认后被换值；
            # secret 原文既不进入确认计算，也不进入审计/响应。
            data["token"] = digest(server.token)
            for field in ("headers", "env"):
                if isinstance(data.get(field), dict):
                    data[field] = {
                        key: digest(value) for key, value in data[field].items()
                    }
            return json.dumps(data, sort_keys=True, ensure_ascii=False)

        def _prepare(raw, existing):
            if not isinstance(raw, dict):
                raise HTTPException(status_code=422, detail="server_required")
            merged = _merge_secrets(raw, existing)
            _ensure_endpoint_credentials(raw, existing, merged)
            try:
                return validate_server(merged)
            except MCPConfigError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e

        def _config_fingerprint(server) -> str:
            """内存中的完整配置指纹，只用于并发冲突比较，绝不写入响应/审计。"""
            if server is None:
                return ""
            return json.dumps(server.to_dict(), sort_keys=True, ensure_ascii=False)

        def _audit(key, preview, mode, nonce):
            from agentcore.diagnostics import record as _record

            _record(
                "config_write",
                key=key,
                new=json.dumps(preview, ensure_ascii=False)[:200],
                mode=mode,
                source_ip=request.client.host if request.client else "",
                confirm_nonce=nonce,
            )

        # test 与 save/delete 共用确认/审计编排；配置读也放进写锁。
        async with ctx._write_lock:
            try:
                cfg = load_config()
            except MCPConfigError as e:
                raise HTTPException(status_code=500, detail="mcp_config_invalid") from e

            base_existing = None
            if action == "delete":
                sid = str(payload.get("id") or "")
                if cfg.by_id(sid) is None:
                    raise HTTPException(status_code=404, detail="mcp_server_not_found")
                server = None
                value_text = f"delete:{sid}"
                confirm_key = "mcp:delete"
                preview = {"id": sid}
            else:
                raw = payload.get("server")
                if not isinstance(raw, dict):
                    if action == "test":
                        existing = cfg.by_id(str(payload.get("id") or ""))
                        if existing is None:
                            raise HTTPException(
                                status_code=404, detail="mcp_server_not_found"
                            )
                        server = existing
                    else:
                        raise HTTPException(status_code=422, detail="server_required")
                else:
                    existing = cfg.by_id(str(raw.get("id") or "").strip().lower())
                    base_existing = existing
                    server = _prepare(raw, existing)
                value_text = _confirm_value(server)
                confirm_key = f"mcp:{action}:{server.id}"
                preview = server.admin_view()
                if action == "test" and server.transport == "stdio":
                    if payload.get("allow_stdio_test") is not True:
                        raise HTTPException(
                            status_code=403,
                            detail="mcp_stdio_test_requires_explicit_opt_in",
                        )

            token = str(payload.get("confirm_token") or "")
            nonce = str(payload.get("confirm_nonce") or "")
            if not token or not nonce:
                nonce = secrets.token_hex(8)
                now = int(time.time())
                if action == "save":
                    ctx._confirm_bases[nonce] = (
                        now,
                        _config_fingerprint(base_existing),
                    )
                for stale in [
                    n for n, (t, _v) in ctx._confirm_bases.items() if t < now - 600
                ]:
                    del ctx._confirm_bases[stale]
                return JSONResponse(
                    {
                        "need_confirm": True,
                        "confirm_token": ctx._confirm_token(
                            nonce, confirm_key, value_text
                        ),
                        "confirm_nonce": nonce,
                        "expires_in": ctx._WRITE_WINDOW,
                        "action": action,
                        "preview": preview,
                    }
                )
            err = None
            if action == "save":
                base = ctx._confirm_bases.get(nonce)
                if base is not None and base[1] != _config_fingerprint(base_existing):
                    ctx._confirm_bases.pop(nonce, None)
                    err = "mcp_config_changed_since_confirm"
            if err is None:
                err = ctx._consume_confirm(nonce, token, confirm_key, value_text)
            if err:
                status = 409 if err == "mcp_config_changed_since_confirm" else 400
                raise HTTPException(status_code=status, detail=err)
            ctx._confirm_bases.pop(nonce, None)

            if action == "test":
                if (
                    payload.get("allow_stdio_test") is not True
                    and server.transport == "stdio"
                ):
                    raise HTTPException(
                        status_code=403,
                        detail="mcp_stdio_test_requires_explicit_opt_in",
                    )
                from agentcore.mcp.confirm import ConfirmationGate
                from agentcore.mcp.drafts import DraftStore
                from agentcore.mcp.manager import MCPManager
                from agentcore.skills.registry import SkillRegistry

                probe = MCPManager(
                    [server],
                    SkillRegistry(),
                    ConfirmationGate(),
                    DraftStore(),
                    output_root=None,
                )
                await probe.start()
                try:
                    await probe.wait_ready(timeout=server.connect_timeout + 5)
                    status = probe.public_status()[0]
                finally:
                    await probe.stop()
                ok = bool(status.get("connected"))
                detail = "连接正常" if ok else "连接失败"
                if ok:
                    detail += f"（tools={status.get('tools', 0)} resources={status.get('resources', 0)} prompts={status.get('prompts', 0)}）"
                _audit(confirm_key, preview, "mcp-server-test", nonce)
                return JSONResponse({"ok": ok, "detail": detail, "status": status})

        # 确认期间可能又有写入：写锁内重读合并，拒绝非 secret 字段变更。
        async with ctx._write_lock:
            try:
                cfg = load_config()
            except MCPConfigError as e:
                raise HTTPException(status_code=500, detail="mcp_config_invalid") from e
            if action == "save":
                current_existing = cfg.by_id(server.id)
                if _config_fingerprint(current_existing) != _config_fingerprint(
                    base_existing
                ):
                    raise HTTPException(
                        status_code=409, detail="mcp_config_changed_since_confirm"
                    )
                server = _prepare(payload["server"], current_existing)
                if _confirm_value(server) != value_text:
                    raise HTTPException(
                        status_code=409, detail="mcp_config_changed_since_confirm"
                    )
            path = config_path()
            backup = None
            try:
                if path.exists():
                    bdir = Path(os.getenv("AGENT_WEB_BACKUP_DIR", "data/backups"))
                    bdir.mkdir(parents=True, exist_ok=True)
                    stamp = time.strftime("%Y%m%d-%H%M%S")
                    backup = bdir / f"mcp-servers-{stamp}-{time.time_ns()}.json"
                    atomic_copy_0600(path, backup)
                    olds = sorted(
                        bdir.glob("mcp-servers-*.json"),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )[10:]
                    for old in olds:
                        old.unlink(missing_ok=True)
                if action == "save":
                    servers = [s for s in cfg.servers if s.id != server.id]
                    servers.append(server)
                    cfg = MCPConfig(servers=tuple(servers), version=1)
                else:
                    cfg = MCPConfig(
                        servers=tuple(s for s in cfg.servers if s.id != sid),
                        version=1,
                    )
                save_config(cfg, path)
            except OSError as e:
                raise ctx._write_os_error(e) from e
        _audit(confirm_key, preview, "mcp-server", nonce)
        return JSONResponse(
            {
                "ok": True,
                "action": action,
                "backup": backup.name if backup else None,
                "restart_required": True,
                "servers": [s.admin_view() for s in cfg.servers],
            }
        )
