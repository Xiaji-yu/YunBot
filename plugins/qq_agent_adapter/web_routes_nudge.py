"""web routes nudge 路由实现。

路由通过 ``ctx`` 延迟访问 web 门面，保留运行时 monkeypatch 语义；
本模块不反向 import web，避免循环导入。
"""

from __future__ import annotations

import json
import os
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
    """主动联系写面：配置保存 / 立即试发。"""

    # ---- 主动联系（nudge）：只读状态 + 全量配置编辑 ----
    # 与人格/provider 同一套写面纪律：两段确认（HMAC 绑定将要写入的
    # 配置文本）+ 2FA + 审计 + 改前备份。配置里只有目标 QQ 与参数，
    # 没有任何凭据；目标 QQ 属于管理员自己的标识，与 provider 面板的
    # endpoint 同口径（web 面本身已 token + CIDR 门禁）。
    @app.post(f"{ctx.PREFIX}/api/nudge/save", dependencies=[Depends(_auth)])
    async def _nudge_save(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        raw = payload.get("config")
        if not isinstance(raw, dict):
            raise HTTPException(status_code=422, detail="config_not_an_object")
        from agentcore.scheduler import nudge as nudge_mod

        # 配置路径不依赖服务实例：targets 还是空时服务根本没注册，
        # 而"写下第一个目标"恰恰是启用它的前提
        path = ctx._nudge_config_path(nudge_mod.DEFAULT_CONFIG_FILE)
        # 前端只提交 UI 渲染的字段：缺的键必须沿用当前配置，不能掉回
        # 内置默认（否则改一次 max_chars 就把 max_failures /
        # retry_delay_seconds 这类没上 UI 的参数静默重置）
        try:
            seed = ctx._boot_config()
        except Exception:
            seed = None
        current = ctx._nudge_config_payload(
            nudge_mod.load_nudge_config(path, config=seed)
        )
        # 复用配置收敛：非法值在这里就被钳制/告警，不会写坏文件
        merged = {**current, **raw}
        cfg = nudge_mod._coerce(merged)
        if not cfg.targets:
            raise HTTPException(
                status_code=422,
                detail="targets_empty（至少配一个 private:<QQ号>）",
            )
        confirm_key = "nudge:save"
        # 确认码绑定"将要写入的配置文本"（含沿用自当前配置的键）：
        # 拿到码也改不了别的内容，别人在此期间改了文件也会让码失效
        file_text = json.dumps(merged, ensure_ascii=False, sort_keys=True)
        preview = {
            "enabled": cfg.enabled,
            "targets": cfg.targets,
            "quiet": f"{cfg.quiet_start}-{cfg.quiet_end}",
            "hot_topics": cfg.hot_topics,
            "memory_events": cfg.memory_events,
            "max_chars": cfg.max_chars,
        }
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        if not token or not nonce:
            nonce = secrets.token_hex(8)
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(nonce, confirm_key, file_text),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "action": "save",
                    "preview": preview,
                }
            )
        err = ctx._consume_confirm(nonce, token, confirm_key, file_text)
        if err:
            raise HTTPException(status_code=400, detail=err)
        async with ctx._write_lock:
            backup = None
            try:
                if path.exists():
                    bdir = Path(os.getenv("AGENT_WEB_BACKUP_DIR", "data/backups"))
                    bdir.mkdir(parents=True, exist_ok=True)
                    stamp = time.strftime("%Y%m%d-%H%M%S")
                    backup = bdir / f"nudge-{stamp}.json"
                    atomic_copy_0600(path, backup)
                    olds = sorted(
                        bdir.glob("nudge-*.json"),
                        key=lambda p: p.stat().st_mtime,
                        reverse=True,
                    )[10:]
                    for old in olds:
                        old.unlink(missing_ok=True)
                ok = nudge_mod.save_nudge_config(path, cfg)
            except OSError as e:
                raise ctx._write_os_error(e) from e
        if not ok:
            raise HTTPException(status_code=500, detail="write_failed")
        svc = ctx._nudge_service()
        if svc is not None:
            svc.reload_config()
        from agentcore.diagnostics import record as _record

        _record(
            "config_write",
            key=confirm_key,
            new=json.dumps(preview, ensure_ascii=False)[:200],
            mode="nudge",
            source_ip=request.client.host if request.client else "",
            confirm_nonce=nonce,
        )
        return JSONResponse({"ok": True, "backup": backup.name if backup else None})

    @app.post(f"{ctx.PREFIX}/api/nudge/run", dependencies=[Depends(_auth)])
    async def _nudge_run(request: Request) -> JSONResponse:
        """立即试发一条：会真的往你私聊发消息，因此仍走两段确认。"""
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        kind = str(payload.get("kind") or "normal")
        if kind not in ("normal", "goodbye"):
            raise HTTPException(status_code=422, detail="bad_kind")
        confirm_key = f"nudge:run:{kind}"
        file_text = kind
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        if not token or not nonce:
            nonce = secrets.token_hex(8)
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(nonce, confirm_key, file_text),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "action": "run",
                    "preview": {"kind": kind},
                }
            )
        err = ctx._consume_confirm(nonce, token, confirm_key, file_text)
        if err:
            raise HTTPException(status_code=400, detail=err)
        svc = ctx._nudge_service()
        if svc is None:
            raise HTTPException(status_code=409, detail="nudge_not_initialized")
        result = await svc.run_now(kind)
        from agentcore.diagnostics import record as _record

        _record(
            "nudge_run",
            kind=kind,
            source_ip=request.client.host if request.client else "",
            confirm_nonce=nonce,
        )
        return JSONResponse({"ok": True, "result": result})
