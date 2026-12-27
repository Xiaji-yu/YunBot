"""web routes backup 路由实现。

路由通过 ``ctx`` 延迟访问 web 门面，保留运行时 monkeypatch 语义；
本模块不反向 import web，避免循环导入。
"""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from pathlib import Path

from plugins.qq_agent_adapter.web_common import (
    Depends,
    HTTPException,
    JSONResponse,
    Request,
)


def mount(app, _auth, ctx) -> None:
    """备份写面：立即备份 / 删除（两段确认 + TOTP + 审计）。"""

    @app.post(f"{ctx.PREFIX}/api/backup/run", dependencies=[Depends(_auth)])
    async def _backup_run(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        cfg = ctx._backup_settings()
        db_url = (os.getenv("DATABASE_URL") or "").strip()
        confirm_value = ctx._backup_run_confirmation_value(cfg, db_url)
        if not token or not nonce:
            nonce = secrets.token_hex(8)
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(
                        nonce, "backup:run", confirm_value
                    ),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "dir": cfg["dir"],
                    "keep": cfg["keep"],
                    "mirror_dir": cfg["mirror_dir"],
                }
            )
        err = ctx._consume_confirm(nonce, token, "backup:run", confirm_value)
        if err:
            raise HTTPException(status_code=400, detail=err)
        if not db_url:
            raise HTTPException(status_code=409, detail="database_url_missing")
        async with ctx._backup_op_lock:
            current_cfg = ctx._backup_settings()
            current_db_url = (os.getenv("DATABASE_URL") or "").strip()
            if (
                ctx._backup_run_confirmation_value(current_cfg, current_db_url)
                != confirm_value
            ):
                raise HTTPException(status_code=409, detail="backup_changed")
            cfg = current_cfg
            db_url = current_db_url
            if ctx._backup_job["running"]:
                raise HTTPException(status_code=409, detail="backup_running")
            ctx._backup_job.update(
                running=True,
                started_at=time.time(),
                last=None,
                last_error=None,
            )

        from agentcore.backup import backup_database

        async def _job() -> None:
            try:
                result = await backup_database(
                    db_url,
                    cfg["dir"],
                    keep=cfg["keep"],
                    mirror_dir=cfg["mirror_dir"] or None,
                )
                ctx._backup_job["last"] = {
                    "name": Path(str(result.get("path") or "")).name,
                    "strategy": result.get("strategy"),
                    "bytes": result.get("bytes"),
                    "pruned": result.get("pruned"),
                    "mirrored": result.get("mirrored"),
                }
            except Exception as e:
                # 不吞：前端从 last_error 看到原因；文件锁/DB 故障都走这里
                ctx._backup_job["last_error"] = f"{type(e).__name__}: {e}"[:300]
                ctx.logger.exception("web manual backup failed")
            finally:
                ctx._backup_job["running"] = False

        ctx._backup_job["_task"] = asyncio.create_task(_job())
        from agentcore.diagnostics import record as _record

        _record(
            "backup_run",
            dir=cfg["dir"],
            keep=cfg["keep"],
            source_ip=ctx._login_client_ip(request),
            confirm_nonce=nonce,
        )
        return JSONResponse({"ok": True, "job": "running"})

    @app.post(f"{ctx.PREFIX}/api/backup/delete", dependencies=[Depends(_auth)])
    async def _backup_delete(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        name = str(payload.get("name") or "")
        cfg = ctx._backup_settings()
        directory = ctx._resolve_dir(cfg["dir"])
        path = ctx._find_backup(directory, name)
        if path is None:
            raise HTTPException(status_code=404, detail="backup_not_found")
        config_identity = ctx._backup_config_identity(cfg)
        file_identity = await asyncio.to_thread(ctx._backup_file_identity, path)
        confirm_value = await asyncio.to_thread(
            ctx._backup_confirmation_value, cfg, path
        )
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        if not token or not nonce:
            st = path.stat()
            nonce = secrets.token_hex(8)
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(
                        nonce, f"backup:delete:{name}", confirm_value
                    ),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "name": name,
                    "bytes": st.st_size,
                    "mtime": st.st_mtime,
                }
            )
        err = ctx._consume_confirm(
            nonce,
            token,
            f"backup:delete:{name}",
            confirm_value,
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        from agentcore.backup.db_backup import (
            BackupIdentityChanged,
            _backup_lock,
            delete_backup_verified,
        )

        async with ctx._backup_op_lock:
            current_cfg = ctx._backup_settings()
            if ctx._backup_config_identity(current_cfg) != config_identity:
                raise HTTPException(status_code=409, detail="backup_changed")
            directory = ctx._resolve_dir(current_cfg["dir"])
            path = ctx._find_backup(directory, name)
            if path is None:
                raise HTTPException(status_code=404, detail="backup_not_found")
            if (
                await asyncio.to_thread(ctx._backup_file_identity, path)
                != file_identity
            ):
                raise HTTPException(status_code=409, detail="backup_changed")
            items = ctx._backup_items(directory)
            if not items:
                raise HTTPException(status_code=404, detail="backup_not_found")
            if items[0]["name"] == name:
                # 最新一份是恢复能力的最后底线，删除必须走 SSH/CLI
                raise HTTPException(status_code=409, detail="latest_protected")
            if ctx._backup_job["running"]:
                raise HTTPException(status_code=409, detail="backup_running")
            try:
                with _backup_lock(directory):
                    st = await asyncio.to_thread(
                        delete_backup_verified, directory, name, file_identity
                    )
            except BackupIdentityChanged as e:
                raise HTTPException(status_code=409, detail="backup_changed") from e
            except RuntimeError as e:
                if "已有备份在运行" in str(e):
                    raise HTTPException(status_code=409, detail="backup_running") from e
                raise
            except FileNotFoundError as e:
                raise HTTPException(status_code=404, detail="backup_not_found") from e
            size = st.st_size
        from agentcore.diagnostics import record as _record

        _record(
            "backup_delete",
            name=name,
            bytes=size,
            source_ip=ctx._login_client_ip(request),
            confirm_nonce=nonce,
        )
        return JSONResponse({"ok": True, "name": name})
