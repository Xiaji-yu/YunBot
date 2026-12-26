"""web routes personas 路由实现。

路由通过 ``ctx`` 延迟访问 web 门面，保留运行时 monkeypatch 语义；
本模块不反向 import web，避免循环导入。
"""

from __future__ import annotations

import json
import os
import secrets
import time
from pathlib import Path

from agentcore.personas.backup import (
    atomic_copy_0600,
    persona_backup_path,
    prune_persona_backups,
)
from plugins.qq_agent_adapter.web_common import (
    Depends,
    HTTPException,
    JSONResponse,
    Request,
)
from plugins.qq_agent_adapter.web_personas import (
    observed_persona_confirm_base,
    persona_confirm_value,
    persona_revision,
    persona_state_text,
    remember_persona_confirm_base,
)


def mount(app, _auth, ctx) -> None:
    """人格写面：保存 / 删除 / 群人格绑定。"""

    # ---- 人格导入/编辑/删除：两段确认（HMAC 绑定最终 md 文本）----
    # 确认码绑定的 file_text 由 manager.render_persona_md 生成——与
    # save 共用同一渲染函数，拿到码也改不了别的名字/别的正文。
    @app.post(f"{ctx.PREFIX}/api/personas/save", dependencies=[Depends(_auth)])
    async def _persona_save(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        pm = ctx._persona_manager()
        if pm is None:
            raise HTTPException(
                status_code=409, detail="persona_manager_not_initialized"
            )
        name = str(payload.get("name") or "").strip()
        description = str(payload.get("description") or "")
        body = str(payload.get("body") or "")
        default = bool(payload.get("default"))
        # 预校验（与确认码解耦：坏输入直接 422，不浪费一次挑战窗口）
        try:
            from agentcore.personas.manager import render_persona_md

            file_text = render_persona_md(name, description, body, default)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        pm.refresh()
        existing = pm.get(name)
        base_text = persona_state_text(pm, name)
        confirm_key = f"persona:save:{name}"
        preview = {
            "name": name,
            "description": description[:80],
            "default": default,
            "body_len": len(body),
            "overwrite": existing is not None,
            "revision": persona_revision(existing),
        }
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        if not token or not nonce:
            nonce = secrets.token_hex(8)
            remember_persona_confirm_base(
                ctx._confirm_bases,
                nonce,
                confirm_key,
                base_text,
                int(time.time()),
            )
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(
                        nonce,
                        confirm_key,
                        persona_confirm_value(base_text, file_text),
                    ),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "action": "save",
                    "preview": preview,
                }
            )
        observed_base = observed_persona_confirm_base(
            ctx._confirm_bases, nonce, confirm_key, base_text
        )
        err = ctx._consume_confirm(
            nonce,
            token,
            confirm_key,
            persona_confirm_value(observed_base, file_text),
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        ctx._confirm_bases.pop(nonce, None)
        if observed_base != base_text:
            raise HTTPException(status_code=409, detail="stale_revision")
        backup = None
        async with ctx._write_lock:  # 单进程写者串行化（备份 + 落盘一体）
            if persona_state_text(pm, name) != base_text:
                raise HTTPException(status_code=409, detail="stale_revision")
            existing = pm.get(name)
            try:
                if existing is not None:
                    # 改前备份：覆盖是唯一会丢旧内容的动作（写面纪律）。
                    # 落点是 web 备份根（AGENT_WEB_BACKUP_DIR，测试注入
                    # tmp）下的 personas/ 子目录——不能用 backup_dir()
                    # 的 .parent：env 覆盖时父目录会撞上 PERSONAS_DIR
                    # （e2e 实测抓到：.bak 落进了人格目录本身）
                    bdir = (
                        Path(os.getenv("AGENT_WEB_BACKUP_DIR", "data/backups"))
                        / "personas"
                    )
                    bdir.mkdir(parents=True, exist_ok=True)
                    # 上轮遗留 M1 三重不一致一并修：① write_bytes 落
                    # 0644（人格正文非凭据但同样不该全局可读）→ O_NOFOLLOW
                    # 0600 一步到位；② 秒级同名，同秒两次保存后者覆前者
                    # → 唯一名（时间戳 + 单调计数）；③ 无滚动 → 每人格
                    # 保留最近 _PERSONA_BAK_KEEP 份。
                    backup = persona_backup_path(bdir, name)
                    atomic_copy_0600(Path(existing.file), backup)
                    prune_persona_backups(bdir, name)
                pm.save(name, description, body, default)
            except ValueError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
            except OSError as e:
                raise ctx._write_os_error(e) from e
        from agentcore.diagnostics import record as _record

        _record(
            "config_write",
            key=confirm_key,
            new=json.dumps(preview, ensure_ascii=False)[:200],
            mode="persona-save",
            source_ip=request.client.host if request.client else "",
            confirm_nonce=nonce,
            backup=backup.name if backup else None,
        )
        return JSONResponse(
            {
                "ok": True,
                "action": "save",
                "name": name,
                "backup": backup.name if backup else None,
            }
        )

    @app.post(f"{ctx.PREFIX}/api/personas/delete", dependencies=[Depends(_auth)])
    async def _persona_delete(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        pm = ctx._persona_manager()
        if pm is None:
            raise HTTPException(
                status_code=409, detail="persona_manager_not_initialized"
            )
        name = str(payload.get("name") or "").strip()
        if not name:
            raise HTTPException(status_code=422, detail="name_required")
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        pm.refresh()
        target = pm.get(name)
        if target is None:
            if token and nonce:
                raise HTTPException(status_code=409, detail="stale_revision")
            raise HTTPException(status_code=404, detail="persona_not_found")
        # 删默认人格会让「未选人格的用户」失去兜底：拒删，先把别的
        # persona 设为 default 再删（或走 SSH）。**判定必须与
        # PersonaManager.default() 同源**——PERSONAS_DEFAULT 指定的默认人格
        # 其 md 标志可能不是 default，只查 target.default 会漏判（删掉后
        # 未选人格的用户静默失去兜底；f76cadf 同款问题在 main 实锤）
        base_text = persona_state_text(pm, name)
        confirm_key = f"persona:delete:{name}"
        preview = {"name": name, "revision": persona_revision(target)}
        if not token or not nonce:
            current_default = pm.default()
            if current_default is not None and current_default.name == target.name:
                raise HTTPException(status_code=409, detail="persona_default")
            nonce = secrets.token_hex(8)
            remember_persona_confirm_base(
                ctx._confirm_bases,
                nonce,
                confirm_key,
                base_text,
                int(time.time()),
            )
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(
                        nonce,
                        confirm_key,
                        persona_confirm_value(base_text, name),
                    ),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "action": "delete",
                    "preview": preview,
                }
            )
        observed_base = observed_persona_confirm_base(
            ctx._confirm_bases, nonce, confirm_key, base_text
        )
        err = ctx._consume_confirm(
            nonce,
            token,
            confirm_key,
            persona_confirm_value(observed_base, name),
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        ctx._confirm_bases.pop(nonce, None)
        if observed_base != base_text:
            raise HTTPException(status_code=409, detail="stale_revision")
        async with ctx._write_lock:
            if persona_state_text(pm, name) != base_text:
                raise HTTPException(status_code=409, detail="stale_revision")
            current_default = pm.default()
            if current_default is not None and current_default.name == target.name:
                raise HTTPException(status_code=409, detail="persona_default")
            try:
                ok = pm.delete(name)
            except ValueError as e:
                raise HTTPException(status_code=422, detail=str(e)) from e
            except OSError as e:
                raise ctx._write_os_error(e) from e
        if not ok:
            raise HTTPException(status_code=404, detail="persona_not_found")
        from agentcore.diagnostics import record as _record

        _record(
            "config_write",
            key=confirm_key,
            new=name,
            mode="persona-delete",
            source_ip=request.client.host if request.client else "",
            confirm_nonce=nonce,
        )
        return JSONResponse({"ok": True, "action": "delete", "name": name})

    @app.post(f"{ctx.PREFIX}/api/personas/group", dependencies=[Depends(_auth)])
    async def _persona_group(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        pm = ctx._persona_manager()
        mem = ctx._memory_store()
        if pm is None or mem is None:
            raise HTTPException(
                status_code=409, detail="persona_system_not_initialized"
            )
        action = str(payload.get("action") or "save").strip().lower()
        group_id = str(payload.get("group_id") or "").strip()
        # 群号必须是 ASCII 数字：全角数字 isdigit() 也会 True（历史坑）
        if not (group_id.isascii() and group_id.isdigit()):
            raise HTTPException(status_code=422, detail="invalid_group_id")
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        if action == "save":
            persona_name = str(payload.get("persona") or "").strip()
            pm.refresh()
            persona = pm.get(persona_name) if persona_name else None
            if persona is None:
                if token and nonce:
                    raise HTTPException(status_code=409, detail="stale_revision")
                raise HTTPException(status_code=422, detail="persona_not_found")
            confirm_key = f"persona:group:{group_id}"
            preview = {"group_id": group_id, "persona": persona.name}
            next_text = f"save:{group_id}:{persona.name}"
        elif action == "delete":
            persona_name = ""
            confirm_key = f"persona:group:{group_id}"
            preview = {"group_id": group_id}
            next_text = f"delete:{group_id}"
        else:
            raise HTTPException(status_code=422, detail="unknown_action")

        async def _base_snapshot() -> str:
            current_group = await mem.get_group_persona(group_id)
            pm.refresh()
            bound_name = persona_name if action == "save" else (current_group or "")
            state = {
                "group_persona": current_group,
                "persona": persona_state_text(pm, bound_name),
            }
            return json.dumps(state, ensure_ascii=False, sort_keys=True)

        base_text = await _base_snapshot()
        value_text = persona_confirm_value(base_text, next_text)
        if not token or not nonce:
            nonce = secrets.token_hex(8)
            remember_persona_confirm_base(
                ctx._confirm_bases,
                nonce,
                confirm_key,
                base_text,
                int(time.time()),
            )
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
        observed_base = observed_persona_confirm_base(
            ctx._confirm_bases, nonce, confirm_key, base_text
        )
        observed_value = persona_confirm_value(observed_base, next_text)
        err = ctx._consume_confirm(
            nonce,
            token,
            confirm_key,
            observed_value,
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        ctx._confirm_bases.pop(nonce, None)
        if observed_base != base_text:
            raise HTTPException(status_code=409, detail="stale_revision")
        async with ctx._write_lock:
            if await _base_snapshot() != base_text:
                raise HTTPException(status_code=409, detail="stale_revision")
            if action == "save":
                await mem.set_group_persona(group_id, preview["persona"])
            else:
                existed = await mem.clear_group_persona(group_id)
                if not existed:
                    raise HTTPException(
                        status_code=404, detail="group_persona_not_found"
                    )
        from agentcore.diagnostics import record as _record

        _record(
            "config_write",
            key=confirm_key,
            new=json.dumps(preview, ensure_ascii=False)[:200],
            mode="persona-group",
            source_ip=request.client.host if request.client else "",
            confirm_nonce=nonce,
        )
        return JSONResponse({"ok": True, "action": action, **preview})
