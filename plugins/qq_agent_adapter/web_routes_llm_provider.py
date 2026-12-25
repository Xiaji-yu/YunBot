"""web routes llm provider 路由实现。

路由通过 ``ctx`` 延迟访问 web 门面，保留运行时 monkeypatch 语义；
本模块不反向 import web，避免循环导入。
"""

from __future__ import annotations

import json
import secrets

from plugins.qq_agent_adapter.web_common import (
    Depends,
    HTTPException,
    JSONResponse,
    Request,
)


def mount(app, _auth, ctx) -> None:
    """LLM provider CRUD：保存 / 删除 / 设主 / 排序 / 测试连接。"""

    # ---- 多 LLM Provider：CRUD / 设主 / 排序 / 测试连接 ----
    # key 只写不回显：GET 的 provider 列表由 model_status().providers 提供，
    # 只含 key_set；本接口的确认码把最终 provider（含 key）绑进 HMAC。
    @app.post(
        f"{ctx.PREFIX}/api/settings/llm/providers",
        dependencies=[Depends(_auth)],
    )
    async def _llm_providers(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        action = str(payload.get("action") or "save").strip().lower()
        from agentcore.llm import providers as ps
        from agentcore.skills.registry import get_shared_llm_client

        client = get_shared_llm_client()
        try:
            cfg = ps.load()
        except FileNotFoundError:
            from agentcore.llm.client import _CFG

            cfg = ps.migrate_from_env(_CFG)
        except Exception as e:
            raise HTTPException(
                status_code=500, detail=f"providers_load:{type(e).__name__}"
            ) from e

        if action == "test":
            pid = str(payload.get("id") or "")
            provider = cfg.by_id(pid)
            if provider is None:
                raise HTTPException(status_code=404, detail="provider_not_found")
            from .model_switch import provider_probe_detail

            detail = await provider_probe_detail(provider)
            # 测试连接会把 key 发到 provider 端点：留审计（不含 key）。
            # 它也是写面唯一不需要两段确认的动作，审计是事后追责的唯一线索。
            from agentcore.diagnostics import record as _record

            _record(
                "config_write",
                key="llm:test",
                new=provider.id,
                mode="llm-provider-test",
                source_ip=request.client.host if request.client else "",
            )
            return JSONResponse({"ok": not detail, "detail": detail})

        if action == "models":
            # 拉上游模型列表（只读、不写配置，故不需要两段确认）。端点/协议/key
            # 可来自表单（新增 provider 还没保存），也可来自已存 provider（编辑时
            # 用服务端 key，不回显）。响应只含白名单过滤后的模型 ID。
            raw = payload.get("provider")
            raw = raw if isinstance(raw, dict) else {}
            pid = str(payload.get("id") or raw.get("id") or "").strip().lower()
            existing = cfg.by_id(pid) if pid else None
            if pid and existing is None:
                raise HTTPException(status_code=404, detail="provider_not_found")
            endpoint = str(
                raw.get("endpoint")
                or raw.get("base_url")
                or (existing.base_url if existing else "")
            ).strip()
            protocol = (
                str(raw.get("protocol") or (existing.protocol if existing else ""))
                .strip()
                .lower()
            )
            api_key = str(raw.get("api_key") or "").strip()
            if existing is not None:
                # H2 同口径：改端点/协议却没给新 key = 把已存 key 发到新端点。
                if (
                    endpoint.rstrip("/") != existing.base_url
                    or protocol != existing.protocol
                ) and not api_key:
                    raise HTTPException(
                        status_code=409,
                        detail="provider_key_required_for_endpoint_change",
                    )
                if not api_key:
                    api_key = existing.api_key
            if not endpoint:
                raise HTTPException(status_code=422, detail="endpoint_required")
            try:
                probe = ps.validate_provider(
                    {
                        "id": pid or "models-probe",
                        "name": "models-probe",
                        "protocol": protocol,
                        "base_url": endpoint,
                        "model": "models-probe",
                        "api_key": api_key,
                    }
                )
            except ps.ProviderConfigError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e

            from agentcore.diagnostics import record as _record
            from agentcore.llm.model_list import ModelListError, fetch_model_ids

            models: list[str] = []
            detail = ""
            try:
                models = await fetch_model_ids(probe)
            except ModelListError as e:
                detail = str(e)
            # 把凭据发到 provider 端点：留审计（不含 key、不含上游响应体）。
            _record(
                "config_write",
                key="llm:models",
                new=f"{probe.protocol}:{probe.public()['endpoint_host']}",
                mode="llm-provider-models",
                source_ip=request.client.host if request.client else "",
            )
            return JSONResponse({"ok": not detail, "models": models, "detail": detail})

        # ---- 先算出待确认的规范值（HMAC 绑定）----
        if action == "save":
            raw = payload.get("provider")
            if not isinstance(raw, dict):
                raise HTTPException(status_code=422, detail="provider_required")
            existing = cfg.by_id(str(raw.get("id") or "").strip().lower())
            merged = dict(raw)
            if existing is not None:
                merged["id"] = existing.id
                # H2：改端点/协议但 key 留空 = 把旧 key 发到新端点（凭据外带）。
                # 必须要求显式提供新 key（或 clear_key）才允许改这两个字段。
                new_endpoint = (
                    str(
                        merged.get("endpoint")
                        or merged.get("base_url")
                        or existing.base_url
                    )
                    .strip()
                    .rstrip("/")
                )
                new_protocol = (
                    str(merged.get("protocol") or existing.protocol).strip().lower()
                )
                key_provided = bool(str(raw.get("api_key") or "").strip()) or bool(
                    payload.get("clear_key")
                )
                if (
                    new_endpoint != existing.base_url
                    or new_protocol != existing.protocol
                ) and not key_provided:
                    raise HTTPException(
                        status_code=409,
                        detail="provider_key_required_for_endpoint_change",
                    )
                if payload.get("clear_key"):
                    merged["api_key"] = ""
                elif not str(raw.get("api_key") or "").strip():
                    merged["api_key"] = existing.api_key
            else:
                merged["api_key"] = str(raw.get("api_key") or "")
                if not str(merged.get("id") or "").strip():
                    used = {p.id for p in cfg.providers}
                    merged["id"] = ps._unique_id(
                        ps._slug(str(merged.get("name") or merged.get("model") or "")),
                        used,
                    )
            try:
                provider = ps.validate_provider(merged)
            except ps.ProviderConfigError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
            value_text = json.dumps(
                provider.__dict__, sort_keys=True, ensure_ascii=False
            )
            confirm_key = f"llm:save:{provider.id}"
            preview = {
                "id": provider.id,
                "name": provider.name,
                "protocol": provider.protocol,
                "model": provider.model,
                "key_set": bool(provider.api_key),
            }
        elif action == "delete":
            pid = str(payload.get("id") or "")
            if cfg.by_id(pid) is None:
                raise HTTPException(status_code=404, detail="provider_not_found")
            if len(cfg.providers) <= 1:
                raise HTTPException(status_code=409, detail="last_provider")
            value_text = f"delete:{pid}"
            confirm_key = "llm:delete"
            preview = {"id": pid}
        elif action in {"set_active", "reorder"}:
            value_text = (
                str(payload.get("id") or "")
                if action == "set_active"
                else ",".join(str(x) for x in payload.get("ids") or [])
            )
            confirm_key = f"llm:{action}"
            preview = {"action": action, "value": value_text}
        else:
            raise HTTPException(status_code=422, detail="unknown_action")

        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        if not token or not nonce:
            nonce = secrets.token_hex(8)
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(nonce, confirm_key, value_text),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "action": action,
                    "preview": preview,
                }
            )
        err = ctx._consume_confirm(
            nonce,
            token,
            confirm_key,
            value_text,
        )
        if err:
            raise HTTPException(status_code=400, detail=err)

        # ---- 提交：先改副本，保存成功后才 reload 运行态 ----
        if action == "save":
            if existing is not None:
                cfg.providers = [
                    provider if p.id == provider.id else p for p in cfg.providers
                ]
            else:
                cfg.providers.append(provider)
                if cfg.by_id(cfg.active) is None:
                    cfg.active = provider.id
        elif action == "delete":
            cfg.providers = [p for p in cfg.providers if p.id != pid]
            if cfg.active == pid:
                cfg.active = next(
                    (p.id for p in cfg.providers if p.enabled),
                    cfg.providers[0].id,
                )
        elif action == "set_active":
            target = cfg.by_id(value_text)
            if target is None:
                raise HTTPException(status_code=404, detail="provider_not_found")
            if not target.enabled:
                raise HTTPException(status_code=409, detail="provider_disabled")
            cfg.active = target.id
        else:  # reorder
            ids = [x for x in value_text.split(",") if x]
            if sorted(ids) != sorted(p.id for p in cfg.providers):
                raise HTTPException(status_code=422, detail="reorder_not_permutation")
            by_id = {p.id: p for p in cfg.providers}
            cfg.providers = [by_id[i] for i in ids]

        try:
            ps.save(cfg)
        except ps.ProviderConfigError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        client.reload_providers()
        from agentcore.diagnostics import record as _record

        _record(
            "config_write",
            key=confirm_key,
            new=json.dumps(preview, ensure_ascii=False)[:200],
            mode="llm-provider",
            source_ip=request.client.host if request.client else "",
            confirm_nonce=nonce,
        )
        return JSONResponse(
            {
                "ok": True,
                "action": action,
                "active": cfg.active,
                "providers": [p.public() for p in cfg.providers],
            }
        )
