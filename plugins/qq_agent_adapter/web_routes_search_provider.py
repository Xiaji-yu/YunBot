"""web routes search provider 路由实现。

路由通过 ``ctx`` 延迟访问 web 门面，保留运行时 monkeypatch 语义；
本模块不反向 import web，避免循环导入。
"""

from __future__ import annotations

import json
import re
import secrets

from plugins.qq_agent_adapter.web_common import (
    Depends,
    HTTPException,
    JSONResponse,
    Request,
)


def mount(app, _auth, ctx) -> None:
    """搜索源 CRUD：保存 / 删除 / 排序 / 测试连接（按顺序 fallback）。"""

    def _load_cfg(sp):
        try:
            return sp.load()
        except FileNotFoundError:
            return sp.migrate_from_env()
        except Exception as e:
            raise HTTPException(
                status_code=500,
                detail=f"search_providers_load:{type(e).__name__}",
            ) from e

    def _check_expected(payload: dict, existing) -> None:
        expected = payload.get("expected_rev")
        if existing is not None:
            if not isinstance(expected, str) or not re.fullmatch(
                r"[0-9a-f]{64}", expected
            ):
                raise HTTPException(
                    status_code=422, detail="provider_expected_rev_required"
                )
            if expected != existing.revision():
                raise HTTPException(status_code=409, detail="stale_revision")
        elif expected not in (None, ""):
            raise HTTPException(status_code=409, detail="stale_revision")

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
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        action = str(payload.get("action") or "save").strip().lower()
        from agentcore.skills import search_providers as sp

        cfg = _load_cfg(sp)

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
                source_ip=ctx._login_client_ip(request),
            )
            return JSONResponse({"ok": not detail, "detail": detail})

        if action not in {"save", "delete", "reorder"}:
            raise HTTPException(status_code=422, detail="unknown_action")

        async with ctx._write_lock:
            cfg = _load_cfg(sp)

            # ---- 先算出待确认的规范值（HMAC 绑定）----
            if action == "save":
                raw = payload.get("provider")
                if not isinstance(raw, dict):
                    raise HTTPException(status_code=422, detail="provider_required")
                existing = cfg.by_id(str(raw.get("id") or "").strip().lower())
                merged = dict(raw)
                raw_key = str(raw.get("api_key") or "").strip()
                clear_key = bool(payload.get("clear_key"))
                if clear_key and raw_key:
                    raise HTTPException(
                        status_code=422, detail="clear_key_and_api_key_conflict"
                    )
                if existing is not None:
                    merged["id"] = existing.id
                    for field_name in ("name", "format", "enabled"):
                        if field_name not in merged:
                            merged[field_name] = getattr(existing, field_name)
                    # M46：显式清空 endpoint 是换回默认端点，不能回落到旧 endpoint。
                    if "endpoint" in merged or "base_url" in merged:
                        raw_ep = (
                            merged.get("endpoint")
                            if "endpoint" in merged
                            else merged.get("base_url")
                        )
                        new_endpoint = str(raw_ep or "").strip().rstrip("/")
                    else:
                        new_endpoint = existing.base_url
                    merged.pop("base_url", None)
                    merged["endpoint"] = new_endpoint
                    new_format = (
                        str(merged.get("format") or existing.format).strip().lower()
                    )
                    merged["format"] = new_format
                    key_provided = bool(raw_key) or clear_key
                    if (
                        new_endpoint != existing.base_url
                        or new_format != existing.format
                    ) and not key_provided:
                        raise HTTPException(
                            status_code=409,
                            detail="provider_key_required_for_endpoint_change",
                        )
                    _check_expected(payload, existing)
                    if clear_key:
                        merged["api_key"] = ""
                    elif not raw_key:
                        merged["api_key"] = existing.api_key
                else:
                    _check_expected(payload, None)
                    merged["api_key"] = raw_key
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
                    "endpoint": provider.base_url,
                    "enabled": provider.enabled,
                    "key_set": bool(provider.api_key),
                    "clear_key": clear_key,
                }
            elif action == "delete":
                pid = str(payload.get("id") or "")
                existing = cfg.by_id(pid)
                if existing is None:
                    raise HTTPException(status_code=404, detail="provider_not_found")
                if len(cfg.providers) <= 1:
                    raise HTTPException(status_code=409, detail="last_provider")
                _check_expected(payload, existing)
                value_text = f"delete:{pid}"
                confirm_key = "search:delete"
                preview = {
                    "id": pid,
                    "name": existing.name,
                    "endpoint": existing.base_url,
                }
            else:  # reorder
                value_text = ",".join(str(x) for x in payload.get("ids") or [])
                confirm_key = "search:reorder"
                preview = {"action": action, "value": value_text}

            token = str(payload.get("confirm_token") or "")
            nonce = str(payload.get("confirm_nonce") or "")
            if not token or not nonce:
                nonce = secrets.token_hex(8)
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
                    raise HTTPException(
                        status_code=422, detail="reorder_not_permutation"
                    )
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
                source_ip=ctx._login_client_ip(request),
                confirm_nonce=nonce,
            )
            return JSONResponse(
                {
                    "ok": True,
                    "action": action,
                    "providers": [p.admin_view() for p in cfg.providers],
                }
            )
