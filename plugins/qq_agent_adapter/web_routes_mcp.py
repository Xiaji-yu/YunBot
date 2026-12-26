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
import tempfile
import time
from dataclasses import replace
from pathlib import Path

from agentcore.mcp.config import is_sensitive_header
from agentcore.personas.backup import atomic_copy_0600
from plugins.qq_agent_adapter.web_common import (
    Depends,
    HTTPException,
    JSONResponse,
    Request,
)


def mount(app, _auth, ctx) -> None:
    """MCP server 配置：保存 / 删除 / 测试连接（凭据只写不回显）。"""

    # 前后端共用同一敏感 header 规则；端点护栏本身按「所有旧非空 header」更严格。
    def _is_sensitive_header(key) -> bool:
        return is_sensitive_header(str(key))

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
            endpoint_change_missing_credentials,
            load_config,
            save_config,
            validate_server,
        )

        def _load_cfg():
            try:
                return load_config()
            except MCPConfigError as e:
                raise HTTPException(status_code=500, detail="mcp_config_invalid") from e

        def _ensure_endpoint_credentials(
            raw: dict, existing, merged: dict, payload: dict
        ) -> None:
            if existing is None:
                return
            transport = str(merged.get("transport") or existing.transport)
            endpoint = str(
                merged.get("url") or merged.get("endpoint") or existing.url
            ).strip()
            if transport not in {"http", "sse"} or endpoint == existing.url:
                return

            token_raw = raw.get("token")
            headers_raw = raw.get("headers")
            env_raw = raw.get("env")
            missing = endpoint_change_missing_credentials(
                existing,
                target_transport=transport,
                target_url=endpoint,
                token_supplied=token_raw if isinstance(token_raw, str) else None,
                headers_supplied=headers_raw if isinstance(headers_raw, dict) else None,
                env_supplied=env_raw if isinstance(env_raw, dict) else None,
                clear_token=payload.get("clear_token") is True,
                clear_headers=payload.get("clear_headers") is True,
                clear_env=payload.get("clear_env") is True,
            )
            if missing:
                raise HTTPException(
                    status_code=409,
                    detail="mcp_credentials_required_for_endpoint_change",
                )

        def _merge_secrets(raw: dict, existing) -> dict:
            merged = dict(raw)
            if existing is None:
                return merged
            target_transport = str(
                merged.get("transport") or existing.transport or "http"
            ).strip()
            if target_transport in {"http", "sse"}:
                token = merged.get("token")
                if token is None or (isinstance(token, str) and not token.strip()):
                    merged["token"] = (
                        "" if payload.get("clear_token") is True else existing.token
                    )
                if payload.get("clear_headers") is True:
                    merged["headers"] = {}
                elif "headers" not in merged:
                    merged["headers"] = dict(existing.headers)
                elif isinstance(merged.get("headers"), dict):
                    headers = dict(merged["headers"])
                    old_headers = {
                        str(k).lower(): v for k, v in existing.headers.items()
                    }
                    for key, value in list(headers.items()):
                        if value == "" and str(key).lower() in old_headers:
                            headers[key] = old_headers[str(key).lower()]
                    merged["headers"] = headers
                # HTTP/SSE 不合并 stdio-only env。
            else:
                if payload.get("clear_env") is True:
                    merged["env"] = {}
                elif "env" not in merged:
                    merged["env"] = dict(existing.env)
                elif isinstance(merged.get("env"), dict):
                    env = dict(merged["env"])
                    for key, value in list(env.items()):
                        if value == "" and key in existing.env:
                            env[key] = existing.env[key]
                    merged["env"] = env
                # stdio 不合并 HTTP-only token/headers。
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
            _ensure_endpoint_credentials(raw, existing, merged, payload)
            try:
                return validate_server(merged)
            except MCPConfigError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e

        def _check_expected(payload: dict, existing) -> tuple[bool, str | None]:
            """校验调用方基于的服务器快照，并返回确认绑定值。"""
            if "expected_exists" not in payload or not isinstance(
                payload["expected_exists"], bool
            ):
                raise HTTPException(
                    status_code=422, detail="mcp_expected_exists_required"
                )
            if "expected_rev" not in payload:
                raise HTTPException(status_code=422, detail="mcp_expected_rev_required")
            expected_exists = payload["expected_exists"]
            expected_rev = payload["expected_rev"]
            if expected_exists:
                if not isinstance(expected_rev, str) or not re.fullmatch(
                    r"[0-9a-f]{64}", expected_rev
                ):
                    raise HTTPException(
                        status_code=422, detail="mcp_expected_rev_invalid"
                    )
            elif expected_rev is not None:
                raise HTTPException(
                    status_code=422, detail="mcp_expected_rev_must_be_null"
                )
            if expected_exists != (existing is not None):
                raise HTTPException(
                    status_code=409, detail="mcp_expected_state_mismatch"
                )
            if expected_exists and expected_rev != existing.revision():
                raise HTTPException(status_code=409, detail="mcp_stale_revision")
            return expected_exists, expected_rev

        def _audit(key, preview, mode, nonce):
            from agentcore.diagnostics import record as _record

            _record(
                "config_write",
                key=key,
                new=json.dumps(preview, ensure_ascii=False)[:200],
                mode=mode,
                source_ip=ctx._login_client_ip(request),
                confirm_nonce=nonce,
            )

        def _resolve_action(cfg, action: str, payload: dict) -> dict:
            if action == "delete":
                sid = str(payload.get("id") or "")
                existing = cfg.by_id(sid)
                expected_exists, expected_rev = _check_expected(payload, existing)
                if existing is None:
                    raise HTTPException(status_code=404, detail="mcp_server_not_found")
                state_text = json.dumps(
                    {
                        "expected_exists": expected_exists,
                        "expected_rev": expected_rev,
                    },
                    sort_keys=True,
                )
                value_text = f"{state_text}|delete:{sid}"
                return {
                    "sid": sid,
                    "existing": existing,
                    "server": None,
                    "state_text": state_text,
                    "value_text": value_text,
                    "confirm_key": "mcp:delete",
                    "preview": {"id": sid},
                }
            raw = payload.get("server")
            if not isinstance(raw, dict):
                if action == "test":
                    existing = cfg.by_id(str(payload.get("id") or ""))
                    expected_exists, expected_rev = _check_expected(payload, existing)
                    if existing is None:
                        raise HTTPException(
                            status_code=404, detail="mcp_server_not_found"
                        )
                    server = existing
                else:
                    raise HTTPException(status_code=422, detail="server_required")
            else:
                existing = cfg.by_id(str(raw.get("id") or "").strip().lower())
                expected_exists, expected_rev = _check_expected(payload, existing)
                server = _prepare(raw, existing)
            state_text = json.dumps(
                {
                    "expected_exists": expected_exists,
                    "expected_rev": expected_rev,
                },
                sort_keys=True,
            )
            value_text = f"{state_text}|{_confirm_value(server)}"
            confirm_key = f"mcp:{action}:{server.id}"
            preview = server.admin_view()
            if (
                action == "test"
                and server.transport == "stdio"
                and payload.get("allow_stdio_test") is not True
            ):
                raise HTTPException(
                    status_code=403,
                    detail="mcp_stdio_test_requires_explicit_opt_in",
                )
            return {
                "sid": None,
                "existing": existing,
                "server": server,
                "state_text": state_text,
                "value_text": value_text,
                "confirm_key": confirm_key,
                "preview": preview,
            }

        # 第一段（或带确认码的第二段校验）只短暂持有全局写锁；测试探测不持锁。
        async with ctx._write_lock:
            cfg = _load_cfg()
            resolved = _resolve_action(cfg, action, payload)
            token = str(payload.get("confirm_token") or "")
            nonce = str(payload.get("confirm_nonce") or "")
            if not token or not nonce:
                nonce = secrets.token_hex(8)
                return JSONResponse(
                    {
                        "need_confirm": True,
                        "confirm_token": ctx._confirm_token(
                            nonce, resolved["confirm_key"], resolved["value_text"]
                        ),
                        "confirm_nonce": nonce,
                        "expires_in": ctx._WRITE_WINDOW,
                        "action": action,
                        "preview": resolved["preview"],
                    }
                )
            err = ctx._consume_confirm(
                nonce, token, resolved["confirm_key"], resolved["value_text"]
            )
            if err:
                raise HTTPException(status_code=400, detail=err)

        confirm_key = resolved["confirm_key"]
        preview = resolved["preview"]
        if action == "test":
            server = resolved["server"]
            from agentcore.mcp.confirm import ConfirmationGate
            from agentcore.mcp.drafts import DraftStore
            from agentcore.mcp.manager import MCPManager
            from agentcore.skills.registry import SkillRegistry

            # 停用 server 用 enabled=True 副本探测（不落盘），避免被误判成连接失败。
            probe_server = (
                replace(server, enabled=True) if not server.enabled else server
            )
            # 探测使用隔离临时草稿目录，绝不触碰生产 DraftStore / 清理活跃草稿。
            with tempfile.TemporaryDirectory(prefix="mcp-probe-") as tmp:
                probe = MCPManager(
                    [probe_server],
                    SkillRegistry(),
                    ConfirmationGate(),
                    DraftStore(Path(tmp) / "drafts"),
                    output_root=None,
                )
                await probe.start()
                try:
                    await probe.wait_ready(
                        timeout=min(float(server.connect_timeout), 10.0) + 2.0
                    )
                    status = dict(probe.public_status()[0])
                finally:
                    await probe.stop()
            status["enabled"] = server.enabled
            ok = bool(status.get("connected"))
            detail = "连接正常" if ok else "连接失败"
            if ok:
                detail += f"（tools={status.get('tools', 0)} resources={status.get('resources', 0)} prompts={status.get('prompts', 0)}）"
            _audit(confirm_key, preview, "mcp-server-test", nonce)
            return JSONResponse({"ok": ok, "detail": detail, "status": status})

        # 保存/删除：确认期间可能又有写入，写锁内重读合并并拒绝快照变更。
        async with ctx._write_lock:
            cfg = _load_cfg()
            if action == "save":
                current_existing = cfg.by_id(
                    str(payload["server"].get("id") or "").strip().lower()
                )
                _check_expected(payload, current_existing)
                server = _prepare(payload["server"], current_existing)
                if (
                    f"{resolved['state_text']}|{_confirm_value(server)}"
                    != resolved["value_text"]
                ):
                    raise HTTPException(
                        status_code=409, detail="mcp_config_changed_since_confirm"
                    )
            else:
                sid = resolved["sid"]
                _check_expected(payload, cfg.by_id(sid))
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
                # 响应以落盘后重读为准，保证归一化视图与实际磁盘一致。
                reloaded = load_config(path)
            except OSError as e:
                raise ctx._write_os_error(e) from e
        _audit(confirm_key, preview, "mcp-server", nonce)
        return JSONResponse(
            {
                "ok": True,
                "action": action,
                "backup": backup.name if backup else None,
                "restart_required": True,
                "servers": [s.admin_view() for s in reloaded.servers],
            }
        )
