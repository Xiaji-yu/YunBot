"""web routes cron 路由实现。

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

    @app.get(f"{ctx.PREFIX}/api/cron", dependencies=[Depends(_auth)])
    async def _cron_list() -> JSONResponse:
        try:
            data = await ctx.cron_web.list_all(_store())
        except ctx.cron_web.CronWebError as e:
            raise HTTPException(status_code=500, detail=str(e)) from e
        su = sorted(_superusers())
        data["default_owner"] = su[0] if su else ""
        data["superusers"] = su
        return JSONResponse(data)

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
            bound = json.dumps(
                {"action": action, "kind": kind, "id": jid, "enabled": enabled},
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            )
            nonce = secrets.token_hex(8)
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(nonce, f"cron_{action}", bound),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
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
                    },
                }
            )
        try:
            item = ctx.cron_web.normalize_payload(raw, _superusers())
        except ctx.cron_web.CronWebError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        nonce = secrets.token_hex(8)
        return JSONResponse(
            {
                "need_confirm": True,
                "confirm_token": ctx._confirm_token(nonce, "cron_save", _bound(item)),
                "confirm_nonce": nonce,
                "expires_in": ctx._WRITE_WINDOW,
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
                },
            }
        )

    @app.post(f"{ctx.PREFIX}/api/cron/save", dependencies=[Depends(_auth)])
    async def _cron_save(request: Request) -> JSONResponse:
        raw = await _read_json(request)
        payload = raw.get("payload")
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="missing_payload")
        try:
            item = ctx.cron_web.normalize_payload(payload, _superusers())
        except ctx.cron_web.CronWebError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        err = ctx._consume_confirm(
            str(raw.get("confirm_nonce") or ""),
            str(raw.get("confirm_token") or ""),
            "cron_save",
            _bound(item),
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        from agentcore.diagnostics import record as _record

        try:
            if item["kind"] == "reminder":
                if _store() is None:
                    # L2：与 delete 端点同口径的 None 预检（修前 AttributeError → 500）
                    raise ctx.cron_web.CronWebError("提醒存储不可用")
                target = await ctx.cron_web.save_reminder(item, _store())
            else:
                target = ctx.cron_web.save_agent_turn(item)
        except ctx.cron_web.CronWebError as e:
            _record(
                "cron_web_save_failed",
                job_kind=item["kind"],
                id=item.get("id") or "",
                reason=str(e),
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
            )
            raise HTTPException(
                status_code=409, detail=f"{type(e).__name__}: {e}"
            ) from e
        _record(
            "cron_web_saved",
            job_kind=item["kind"],
            id=target,
            trusted=item["trusted"],
            enabled=item["enabled"],
        )
        return JSONResponse({"ok": True, "id": target, "kind": item["kind"]})

    @app.post(f"{ctx.PREFIX}/api/cron/toggle", dependencies=[Depends(_auth)])
    async def _cron_toggle(request: Request) -> JSONResponse:
        raw = await _read_json(request)
        kind = str(raw.get("kind") or "agent_turn")
        jid = str(raw.get("id") or "")
        enabled = bool(raw.get("enabled"))
        if kind != "agent_turn":
            raise HTTPException(status_code=400, detail="reminder_toggle_unsupported")
        err = ctx._consume_confirm(
            str(raw.get("confirm_nonce") or ""),
            str(raw.get("confirm_token") or ""),
            "cron_toggle",
            json.dumps(
                {"action": "toggle", "kind": kind, "id": jid, "enabled": enabled},
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            ),
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        try:
            ctx.cron_web.toggle_agent_turn(jid, enabled)
        except ctx.cron_web.CronWebError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        from agentcore.diagnostics import record as _record

        _record("cron_web_toggled", id=jid, enabled=enabled)
        return JSONResponse({"ok": True, "enabled": enabled})

    @app.post(f"{ctx.PREFIX}/api/cron/delete", dependencies=[Depends(_auth)])
    async def _cron_delete(request: Request) -> JSONResponse:
        raw = await _read_json(request)
        kind = str(raw.get("kind") or "agent_turn")
        jid = str(raw.get("id") or "")
        err = ctx._consume_confirm(
            str(raw.get("confirm_nonce") or ""),
            str(raw.get("confirm_token") or ""),
            "cron_delete",
            json.dumps(
                {"action": "delete", "kind": kind, "id": jid, "enabled": False},
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            ),
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        try:
            if kind == "reminder":
                store = _store()
                if store is None:
                    raise ctx.cron_web.CronWebError("提醒存储不可用")
                ok = await store.schedule_cancel(jid, user_id=None)
                if not ok:
                    raise ctx.cron_web.CronWebError("提醒不存在（可能已被删除）")
            else:
                ctx.cron_web.delete_agent_turn(jid)
        except ctx.cron_web.CronWebError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        from agentcore.diagnostics import record as _record

        _record("cron_web_deleted", job_kind=kind, id=jid)
        return JSONResponse({"ok": True})

    @app.post(f"{ctx.PREFIX}/api/cron/run", dependencies=[Depends(_auth)])
    async def _cron_run(request: Request) -> JSONResponse:
        raw = await _read_json(request)
        jid = str(raw.get("id") or "")
        err = ctx._consume_confirm(
            str(raw.get("confirm_nonce") or ""),
            str(raw.get("confirm_token") or ""),
            "cron_run",
            json.dumps(
                {"action": "run", "kind": "agent_turn", "id": jid, "enabled": False},
                ensure_ascii=False,
                sort_keys=True,
                default=str,
            ),
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        try:
            msg = ctx.cron_web.run_agent_turn(jid)
        except ctx.cron_web.CronWebError as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        from agentcore.diagnostics import record as _record

        _record("cron_web_run", id=jid)
        return JSONResponse({"ok": True, "message": msg})
