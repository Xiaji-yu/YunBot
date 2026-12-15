"""web routes search provider 路由实现。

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
    """搜索源 CRUD：保存 / 删除 / 排序 / 测试连接（按顺序 fallback）。"""

    # ---- 多搜索源：CRUD / 排序 / 测试连接（fallback 容错）----
    # key 只写不回显：GET 的源列表由 model_config.search.providers 提供
    # （admin_view，只含 key_set）；本接口的确认码把最终源（含 key）绑进 HMAC。
    # 无 set_active：搜索按列表顺序 fallback，顺序即优先级（reorder 调整）。
    @app.post(
        f"{ctx.PREFIX}/api/settings/search/providers",
        dependencies=[Depends(_auth)],
    )
    async def _search_providers(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        action = str(payload.get("action") or "save").strip().lower()
        from agentcore.skills import search_providers as sp

        try:
            cfg = sp.load()
        except FileNotFoundError:
            cfg = sp.migrate_from_env()
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"search_providers_load:{type(e).__name__}",
            ) from e

        if action == "test":
            pid = str(payload.get("id") or "")
            provider = cfg.by_id(pid)
            if provider is None:
                raise HTTPException(status_code=404, detail="provider_not_found")
            detail = await ctx._search_probe_detail(provider)
            from agentcore.diagnostics import record as _record

            _record(
                "config_write",
                key="search:test",
                new=provider.id,
                mode="search-provider-test",
                source_ip=request.client.host if request.client else "",
            )
            return JSONResponse({"ok": not detail, "detail": detail})

        # ---- 先算出待确认的规范值（HMAC 绑定）----
        if action == "save":
            raw = payload.get("provider")
            if not isinstance(raw, dict):
                raise HTTPException(status_code=422, detail="provider_required")
            existing = cfg.by_id(str(raw.get("id") or "").strip().lower())
            merged = dict(raw)
            if existing is not None:
                merged["id"] = existing.id
                # H2：改端点/格式但 key 留空 = 把旧 key 发到新端点（凭据外带）。
                new_endpoint = (
                    str(
                        merged.get("endpoint")
                        or merged.get("base_url")
                        or existing.base_url
                    )
                    .strip()
                    .rstrip("/")
                )
                new_format = (
                    str(merged.get("format") or existing.format).strip().lower()
                )
                key_provided = bool(str(raw.get("api_key") or "").strip()) or bool(
                    payload.get("clear_key")
                )
                if (
                    new_endpoint != existing.base_url or new_format != existing.format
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
                    merged["id"] = sp._unique_id(
                        sp._slug(str(merged.get("name") or "")),
                        used,
                    )
            try:
                provider = sp.validate_provider(merged)
            except sp.SearchProviderConfigError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
            value_text = json.dumps(
                provider.__dict__, sort_keys=True, ensure_ascii=False
            )
            confirm_key = f"search:save:{provider.id}"
            preview = {
                "id": provider.id,
                "name": provider.name,
                "format": provider.format,
                "key_set": bool(provider.api_key),
            }
        elif action == "delete":
            pid = str(payload.get("id") or "")
            if cfg.by_id(pid) is None:
                raise HTTPException(status_code=404, detail="provider_not_found")
            if len(cfg.providers) <= 1:
                raise HTTPException(status_code=409, detail="last_provider")
            value_text = f"delete:{pid}"
            confirm_key = "search:delete"
            preview = {"id": pid}
        elif action == "reorder":
            value_text = ",".join(str(x) for x in payload.get("ids") or [])
            confirm_key = "search:reorder"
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
        elif action == "delete":
            cfg.providers = [p for p in cfg.providers if p.id != pid]
        else:  # reorder
            ids = [x for x in value_text.split(",") if x]
            if sorted(ids) != sorted(p.id for p in cfg.providers):
                raise HTTPException(status_code=422, detail="reorder_not_permutation")
            by_id = {p.id: p for p in cfg.providers}
            cfg.providers = [by_id[i] for i in ids]

        try:
            sp.save(cfg)
        except sp.SearchProviderConfigError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        from agentcore.diagnostics import record as _record

        _record(
            "config_write",
            key=confirm_key,
            new=json.dumps(preview, ensure_ascii=False)[:200],
            mode="search-provider",
            source_ip=request.client.host if request.client else "",
            confirm_nonce=nonce,
        )
        return JSONResponse(
            {
                "ok": True,
                "action": action,
                "providers": [p.public() for p in cfg.providers],
            }
        )
