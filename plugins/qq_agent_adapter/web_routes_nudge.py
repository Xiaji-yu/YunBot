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

    def _snapshot():
        from agentcore.scheduler import nudge as nudge_mod
        from agentcore.scheduler.nudge_config import config_revision

        path = ctx._nudge_config_path(nudge_mod.DEFAULT_CONFIG_FILE)
        try:
            seed = ctx._boot_config()
        except Exception:
            seed = None
        cfg = nudge_mod.load_nudge_config(path, config=seed)
        current = ctx._nudge_config_payload(cfg)
        return path, cfg, current, config_revision(cfg)

    def _remember_revision(nonce: str, revision: str) -> None:
        now = int(time.time())
        ctx._confirm_bases[nonce] = (now, revision)
        for stale in [
            n for n, (at, _value) in ctx._confirm_bases.items() if at < now - 600
        ]:
            del ctx._confirm_bases[stale]

    def _take_revision(nonce: str, token: str, key: str, bound: str) -> str:
        base = ctx._confirm_bases.pop(nonce, None)
        if base is None:
            err = ctx._consume_confirm(nonce, token, key, bound)
            if err:
                raise HTTPException(status_code=400, detail=err)
            raise HTTPException(status_code=409, detail="stale_revision")
        return base[1]

    def _check_fields(payload: dict, *, target: str, revision: str) -> None:
        supplied_target = payload.get("target")
        if supplied_target is not None and str(supplied_target) != target:
            raise HTTPException(status_code=409, detail="target_changed")
        supplied_revision = payload.get("revision", payload.get("base_revision"))
        if supplied_revision is not None and str(supplied_revision) != revision:
            raise HTTPException(status_code=409, detail="stale_revision")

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
        from agentcore.scheduler.nudge_config import config_revision

        # 配置路径不依赖服务实例：targets 还是空时服务根本没注册，
        # 而"写下第一个目标"恰恰是启用它的前提。前端只提交 UI 渲染的字段：
        # 缺的键沿用当前配置，不能掉回内置默认。
        path, _current_cfg, current, revision = _snapshot()
        # 复用配置收敛：非法值在这里就被钳制/告警，不会写坏文件
        merged = {**current, **raw}
        cfg = nudge_mod._coerce(merged)
        if not cfg.targets:
            raise HTTPException(
                status_code=422,
                detail="targets_empty（至少配一个 private:<QQ号>）",
            )
        confirm_key = "nudge:save"
        target = cfg.targets[0]
        # 确认码同时绑定将要写入的配置、最终首目标与预览时的配置版本。
        file_text = json.dumps(
            {"config": merged, "target": target, "revision": revision},
            ensure_ascii=False,
            sort_keys=True,
        )
        preview = {
            "enabled": cfg.enabled,
            "targets": cfg.targets,
            "target": target,
            "revision": revision,
            "quiet": f"{cfg.quiet_start}-{cfg.quiet_end}",
            "hot_topics": cfg.hot_topics,
            "memory_events": cfg.memory_events,
            "max_chars": cfg.max_chars,
        }
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        if not token or not nonce:
            nonce = secrets.token_hex(8)
            _remember_revision(nonce, revision)
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(nonce, confirm_key, file_text),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "action": "save",
                    "revision": revision,
                    "preview": preview,
                }
            )
        base_revision = _take_revision(nonce, token, confirm_key, file_text)
        if base_revision != revision:
            raise HTTPException(status_code=409, detail="stale_revision")
        _check_fields(payload, target=target, revision=revision)
        if _snapshot()[3] != revision:
            raise HTTPException(status_code=409, detail="stale_revision")
        err = ctx._consume_confirm(nonce, token, confirm_key, file_text)
        if err:
            raise HTTPException(status_code=400, detail=err)
        async with ctx._write_lock:
            if _snapshot()[3] != revision:
                raise HTTPException(status_code=409, detail="stale_revision")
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
        return JSONResponse(
            {
                "ok": True,
                "backup": backup.name if backup else None,
                "revision": config_revision(cfg),
            }
        )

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
        _path, cfg, _current, revision = _snapshot()
        target = cfg.targets[0] if cfg.targets else ""
        file_text = json.dumps(
            {"kind": kind, "target": target, "revision": revision},
            ensure_ascii=False,
            sort_keys=True,
        )
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        if not token or not nonce:
            nonce = secrets.token_hex(8)
            _remember_revision(nonce, revision)
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(nonce, confirm_key, file_text),
                    "confirm_nonce": nonce,
                    "expires_in": ctx._WRITE_WINDOW,
                    "action": "run",
                    "revision": revision,
                    "preview": {"kind": kind, "target": target, "revision": revision},
                }
            )
        base_revision = _take_revision(nonce, token, confirm_key, file_text)
        if base_revision != revision:
            raise HTTPException(status_code=409, detail="stale_revision")
        _check_fields(payload, target=target, revision=revision)
        _latest_path, latest_cfg, _latest_current, latest_revision = _snapshot()
        latest_target = latest_cfg.targets[0] if latest_cfg.targets else ""
        if latest_revision != revision or latest_target != target:
            raise HTTPException(status_code=409, detail="stale_revision")
        err = ctx._consume_confirm(nonce, token, confirm_key, file_text)
        if err:
            raise HTTPException(status_code=400, detail=err)
        svc = ctx._nudge_service()
        if svc is None:
            raise HTTPException(status_code=409, detail="nudge_not_initialized")
        from agentcore.scheduler.nudge import NudgeRunConflict

        try:
            result = await svc.run_now(kind, target=target, revision=revision)
        except NudgeRunConflict as e:
            raise HTTPException(status_code=409, detail=str(e)) from e
        from agentcore.diagnostics import record as _record

        _record(
            "nudge_run",
            nudge_kind=kind,
            target=target,
            revision=revision,
            source_ip=request.client.host if request.client else "",
            confirm_nonce=nonce,
        )
        return JSONResponse(
            {"ok": True, "result": result, "target": target, "revision": revision}
        )
