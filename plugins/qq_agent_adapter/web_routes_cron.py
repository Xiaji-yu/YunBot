"""web routes cron 路由实现。

路由通过 ``ctx`` 延迟访问 web 门面，保留运行时 monkeypatch 语义；
本模块不反向 import web，避免循环导入。
"""

from __future__ import annotations

import json
import secrets
import time

from plugins.qq_agent_adapter.web_common import (
    Depends,
    HTTPException,
    JSONResponse,
    Request,
)


def mount(app, _auth, ctx) -> None:
    """「定时」页写面：预览 / 保存 / 启停 / 删除 / 试跑（两段确认 + 审计）。"""

    def _superusers() -> set[str]:
        from agentcore.workspace.utils import load_superusers

        return load_superusers()

    def _store():
        try:
            from nonebot import get_driver

            return getattr(get_driver(), "_agent_memory", None)
        except Exception:
            # 测试/只读装配下没有 driver：提醒面降级为空列表，不影响任务面
            return None

    async def _read_json(request: Request) -> dict:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        return payload

    def _bound(item: dict) -> str:
        # challenge 绑定**规范化后**的完整字段：确认框看到的值 = 实际落盘值
        return json.dumps(item, ensure_ascii=False, sort_keys=True, default=str)

    def _remember_revision(nonce: str, revision: str) -> None:
        now = int(time.time())
        ctx._confirm_bases[nonce] = (now, revision)
        for stale in [
            n for n, (at, _value) in ctx._confirm_bases.items() if at < now - 600
        ]:
            del ctx._confirm_bases[stale]
        if len(ctx._confirm_bases) > 256:
            ordered = sorted(ctx._confirm_bases, key=lambda n: ctx._confirm_bases[n][0])
            for stale in ordered[: len(ctx._confirm_bases) - 256]:
                ctx._confirm_bases.pop(stale, None)

    def _take_revision(nonce: str, token: str, key: str, bound: str) -> str:
        base = ctx._confirm_bases.pop(nonce, None)
        if base is None:
            # 兼容旧错误码：无 challenge/篡改/重放仍返回原来的 400。有效令牌
            # 但版本记忆丢失（例如进程重启）时 fail-closed，不允许绕过版本校验。
            err = ctx._consume_confirm(nonce, token, key, bound)
            if err:
                raise HTTPException(status_code=400, detail=err)
            raise HTTPException(status_code=409, detail="stale_revision")
        return base[1]

    def _check_revision_field(raw: dict, revision: str) -> None:
        sources = [raw]
        if isinstance(raw.get("payload"), dict):
            sources.append(raw["payload"])
        for source in sources:
            supplied = source.get("revision", source.get("base_revision"))
            if supplied is not None and str(supplied) != revision:
                raise HTTPException(status_code=409, detail="stale_revision")

    async def _current_revision(kind: str, job_id: str) -> str:
        if kind == "agent_turn":
            hit = ctx.cron_web.find_agent_turn(job_id)
            return hit.revision() if hit is not None else ""
        if kind == "reminder":
            store = _store()
            if store is None:
                return "unavailable"
            hit = await ctx.cron_web.find_reminder(store, job_id)
            return ctx.cron_web.reminder_revision(hit) if hit is not None else ""
        raise HTTPException(status_code=422, detail="任务类型不合法")

    async def _current_tz(kind: str, job_id: str) -> str:
        from agentcore import tz as tz_mod

        try:
            if kind == "agent_turn":
                hit = ctx.cron_web.find_agent_turn(job_id)
                return str((hit.tz if hit is not None else "") or tz_mod.zoneinfo())
            store = _store()
            if store is not None:
                hit = await ctx.cron_web.find_reminder(store, job_id)
                if hit is not None:
                    return str(hit.get("tz") or tz_mod.zoneinfo())
        except Exception:
            pass
        return str(tz_mod.zoneinfo())

    def _job_error_status(error: Exception) -> int:
        msg = str(error)
        if msg == "stale_revision":
            return 409
        if "没有 id" in msg or "不存在" in msg:
            return 404
        return 409

    def _ip(request: Request) -> str:
        try:
            return ctx._login_client_ip(request)
        except Exception:
            return ""

    def _action_bound(
        action: str, kind: str, job_id: str, enabled: bool, revision: str
    ) -> str:
        return json.dumps(
            {
                "action": action,
                "kind": kind,
                "id": job_id,
                "enabled": enabled,
                "revision": revision,
            },
            ensure_ascii=False,
            sort_keys=True,
            default=str,
        )

    @app.get(f"{ctx.PREFIX}/api/cron", dependencies=[Depends(_auth)])
    async def _cron_list() -> JSONResponse:
        try:
            data = await ctx.cron_web.list_all(_store())
        except ctx.cron_web.CronWebError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        from agentcore import tz as tz_mod

        su = sorted(_superusers())
        data["default_owner"] = su[0] if su else ""
        data["superusers"] = su
        data["default_tz"] = str(tz_mod.zoneinfo())
        return JSONResponse(data)

    @app.get(
        f"{ctx.PREFIX}/api/cron/detail/{{kind}}/{{job_id}}",
        dependencies=[Depends(_auth)],
    )
    async def _cron_detail(kind: str, job_id: str) -> JSONResponse:
        if kind not in {"agent_turn", "reminder"}:
            raise HTTPException(status_code=422, detail="任务类型不合法")
        try:
            if kind == "agent_turn":
                detail = ctx.cron_web.agent_turn_detail(job_id)
            else:
                store = _store()
                if store is None:
                    raise HTTPException(status_code=409, detail="提醒存储不可用")
                detail = await ctx.cron_web.reminder_detail(store, job_id)
        except ctx.cron_web.CronWebError as e:
            status = 404 if str(e) in {"job_not_found", "reminder_not_found"} else 500
            raise HTTPException(status_code=status, detail=str(e)) from e
        return JSONResponse(detail)

    @app.post(f"{ctx.PREFIX}/api/cron/preview", dependencies=[Depends(_auth)])
    async def _cron_preview(request: Request) -> JSONResponse:
        raw = await _read_json(request)
        # M4（REVIEW-e079b8d..3a3ce4a）：toggle/delete 与 save 同走两段确认——
        # AGENTS「定时页写操作两段确认」声称此前只覆盖 save，启停/删除绕过
        # 页面即可直达。preview 按 action 分流：save 用完整表单 normalize；
        # toggle/delete 只绑「操作对象 + 目标值」，防确认框与实际写入不一致。
        action = str(raw.get("action") or "save")
        if action in ("toggle", "delete", "run"):
            kind = str(raw.get("kind") or "agent_turn")
            jid = str(raw.get("id") or "")
            enabled = bool(raw.get("enabled"))
            if action in ("toggle", "run") and kind != "agent_turn":
                raise HTTPException(
                    status_code=400, detail="reminder_toggle_unsupported"
                )
            if not jid:
                raise HTTPException(status_code=422, detail="missing_id")
            revision = await _current_revision(kind, jid)
            if not revision:
                raise HTTPException(status_code=404, detail="job_not_found")
            if revision == "unavailable":
                raise HTTPException(status_code=409, detail="提醒存储不可用")
            # L04：toggle/delete/run 与 save 同口径校验调用方提交的 revision。
            _check_revision_field(raw, revision)
            current_tz = await _current_tz(kind, jid)
            bound = _action_bound(action, kind, jid, enabled, revision)
            nonce = secrets.token_hex(8)
            _remember_revision(nonce, revision)
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(nonce, f"cron_{action}", bound),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "revision": revision,
                    "preview": {
                        "name": jid,
                        "kind": kind,
                        "cron": "",
                        "next_run_text": "",
                        "target": "",
                        "trusted": False,
                        "enabled": enabled,
                        "summary": ("启用" if enabled else "停用")
                        if action == "toggle"
                        else ("试跑（真实执行）" if action == "run" else "删除"),
                        "delete_after_run": False,
                        "revision": revision,
                        "tz": current_tz,
                    },
                }
            )
        try:
            item = ctx.cron_web.normalize_payload(raw, _superusers())
        except ctx.cron_web.CronWebError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        revision = (
            await _current_revision(item["kind"], item["id"]) if item["id"] else ""
        )
        if item["id"]:
            _check_revision_field(raw, revision)
        nonce = secrets.token_hex(8)
        _remember_revision(nonce, revision)
        bound = _bound({**item, "revision": revision})
        return JSONResponse(
            {
                "need_confirm": True,
                "confirm_token": ctx._confirm_token(nonce, "cron_save", bound),
                "confirm_nonce": nonce,
                "expires_in": ctx._WRITE_WINDOW,
                "revision": revision,
                "preview": {
                    "name": item["name"],
                    "kind": item["kind"],
                    "cron": item["cron"],
                    "next_run_text": item["next_run_text"],
                    "target": item["target"],
                    "trusted": item["trusted"],
                    "enabled": item["enabled"],
                    "summary": ctx.cron_web.describe(item),
                    "delete_after_run": item["delete_after_run"],
                    "revision": revision,
                    "tz": item.get("tz") or "",
                },
            }
        )

    @app.post(f"{ctx.PREFIX}/api/cron/save", dependencies=[Depends(_auth)])
    async def _cron_save(request: Request) -> JSONResponse:
        raw = await _read_json(request)
        source_ip = _ip(request)
        payload = raw.get("payload")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="missing_payload")
        try:
            item = ctx.cron_web.normalize_payload(payload, _superusers())
        except ctx.cron_web.CronWebError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        nonce = str(raw.get("confirm_nonce") or "")
        token = str(raw.get("confirm_token") or "")
        revision = _take_revision(nonce, token, "cron_save", _bound(item))
        _check_revision_field(raw, revision)
        current_revision = (
            await _current_revision(item["kind"], item["id"]) if item["id"] else ""
        )
        if current_revision != revision:
            raise HTTPException(status_code=409, detail="stale_revision")
        err = ctx._consume_confirm(
            nonce,
            token,
            "cron_save",
            _bound({**item, "revision": revision}),
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        from agentcore.diagnostics import record as _record

        try:
            if item["kind"] == "reminder":
                if _store() is None:
                    # L2：与 delete 端点同口径的 None 预检（修前 AttributeError → 500）
                    raise ctx.cron_web.CronWebError("提醒存储不可用")
                target = await ctx.cron_web.save_reminder(
                    item, _store(), expected_revision=revision
                )
            else:
                target = ctx.cron_web.save_agent_turn(item, expected_revision=revision)
        except ctx.cron_web.CronWebError as e:
            _record(
                "cron_web_save_failed",
                job_kind=item["kind"],
                id=item.get("id") or "",
                reason=str(e),
                source_ip=source_ip,
                confirm_nonce=nonce,
            )
            raise HTTPException(status_code=409, detail=str(e)) from e
        except Exception as e:
            # add 成功、cancel 失败等路径可能已有部分写入：必须留服务端日志
            # 与失败审计，不能只把异常文本回给浏览器。
            ctx.logger.exception("cron save failed")
            _record(
                "cron_web_save_failed",
                job_kind=item["kind"],
                id=item.get("id") or "",
                reason=type(e).__name__,
                source_ip=source_ip,
                confirm_nonce=nonce,
            )
            raise HTTPException(
                status_code=409, detail=f"cron_save_failed:{type(e).__name__}"
            ) from e
        _record(
            "cron_web_saved",
            job_kind=item["kind"],
            id=target,
            trusted=item["trusted"],
            enabled=item["enabled"],
            source_ip=source_ip,
            confirm_nonce=nonce,
        )
        return JSONResponse({"ok": True, "id": target, "kind": item["kind"]})

    @app.post(f"{ctx.PREFIX}/api/cron/toggle", dependencies=[Depends(_auth)])
    async def _cron_toggle(request: Request) -> JSONResponse:
        raw = await _read_json(request)
        source_ip = _ip(request)
        kind = str(raw.get("kind") or "agent_turn")
        jid = str(raw.get("id") or "")
        enabled = bool(raw.get("enabled"))
        if kind != "agent_turn":
            raise HTTPException(status_code=400, detail="reminder_toggle_unsupported")
        nonce = str(raw.get("confirm_nonce") or "")
        token = str(raw.get("confirm_token") or "")
        revision = _take_revision(
            nonce, token, "cron_toggle", _action_bound("toggle", kind, jid, enabled, "")
        )
        _check_revision_field(raw, revision)
        current_revision = await _current_revision(kind, jid)
        if current_revision != revision:
            raise HTTPException(status_code=409, detail="stale_revision")
        err = ctx._consume_confirm(
            nonce,
            token,
            "cron_toggle",
            _action_bound("toggle", kind, jid, enabled, revision),
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        from agentcore.diagnostics import record as _record

        try:
            ctx.cron_web.toggle_agent_turn(jid, enabled, expected_revision=revision)
        except ctx.cron_web.CronWebError as e:
            _record(
                "cron_web_toggle_failed",
                id=jid,
                enabled=enabled,
                reason=str(e),
                source_ip=source_ip,
                confirm_nonce=nonce,
            )
            raise HTTPException(status_code=_job_error_status(e), detail=str(e)) from e

        _record(
            "cron_web_toggled",
            id=jid,
            enabled=enabled,
            source_ip=source_ip,
            confirm_nonce=nonce,
        )
        return JSONResponse({"ok": True, "enabled": enabled})

    @app.post(f"{ctx.PREFIX}/api/cron/delete", dependencies=[Depends(_auth)])
    async def _cron_delete(request: Request) -> JSONResponse:
        raw = await _read_json(request)
        source_ip = _ip(request)
        kind = str(raw.get("kind") or "agent_turn")
        jid = str(raw.get("id") or "")
        nonce = str(raw.get("confirm_nonce") or "")
        token = str(raw.get("confirm_token") or "")
        revision = _take_revision(
            nonce, token, "cron_delete", _action_bound("delete", kind, jid, False, "")
        )
        _check_revision_field(raw, revision)
        current_revision = await _current_revision(kind, jid)
        if current_revision != revision:
            raise HTTPException(status_code=409, detail="stale_revision")
        err = ctx._consume_confirm(
            nonce,
            token,
            "cron_delete",
            _action_bound("delete", kind, jid, False, revision),
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        from agentcore.diagnostics import record as _record

        try:
            if kind == "reminder":
                store = _store()
                if store is None:
                    raise ctx.cron_web.CronWebError("提醒存储不可用")
                await ctx.cron_web.delete_reminder(
                    jid, store, expected_revision=revision
                )
            else:
                ctx.cron_web.delete_agent_turn(jid, expected_revision=revision)
        except ctx.cron_web.CronWebError as e:
            _record(
                "cron_web_delete_failed",
                job_kind=kind,
                id=jid,
                reason=str(e),
                source_ip=source_ip,
                confirm_nonce=nonce,
            )
            raise HTTPException(status_code=_job_error_status(e), detail=str(e)) from e

        _record(
            "cron_web_deleted",
            job_kind=kind,
            id=jid,
            source_ip=source_ip,
            confirm_nonce=nonce,
        )
        return JSONResponse({"ok": True})

    @app.post(f"{ctx.PREFIX}/api/cron/run", dependencies=[Depends(_auth)])
    async def _cron_run(request: Request) -> JSONResponse:
        raw = await _read_json(request)
        source_ip = _ip(request)
        jid = str(raw.get("id") or "")
        nonce = str(raw.get("confirm_nonce") or "")
        token = str(raw.get("confirm_token") or "")
        revision = _take_revision(
            nonce,
            token,
            "cron_run",
            _action_bound("run", "agent_turn", jid, False, ""),
        )
        _check_revision_field(raw, revision)
        current_revision = await _current_revision("agent_turn", jid)
        if current_revision != revision:
            raise HTTPException(status_code=409, detail="stale_revision")
        err = ctx._consume_confirm(
            nonce,
            token,
            "cron_run",
            _action_bound("run", "agent_turn", jid, False, revision),
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        from agentcore.diagnostics import record as _record

        try:
            started = ctx.cron_web.start_agent_turn_run(jid, expected_revision=revision)
        except ctx.cron_web.CronWebError as e:
            _record(
                "cron_web_run_failed",
                id=jid,
                reason=str(e),
                source_ip=source_ip,
                confirm_nonce=nonce,
            )
            raise HTTPException(status_code=409, detail=str(e)) from e

        _record(
            "cron_web_run",
            id=jid,
            run_id=started["run_id"],
            source_ip=source_ip,
            confirm_nonce=nonce,
        )
        return JSONResponse(
            {"ok": True, "message": started["message"], "run_id": started["run_id"]}
        )
