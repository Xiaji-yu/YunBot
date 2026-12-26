"""web routes reboot 路由实现。

路由通过 ``ctx`` 延迟访问 web 门面，保留运行时 monkeypatch 语义；
本模块不反向 import web，避免循环导入。
"""

from __future__ import annotations

import secrets

from plugins.qq_agent_adapter.web_common import (
    Depends,
    HTTPException,
    JSONResponse,
    Request,
)


def mount(app, _auth, ctx) -> None:
    """重启面：与写面同门禁 + 两段确认。"""

    # ---- 重启面：与写面同门禁 + 两段确认（QQ /reboot 是 superuser 直执行）----
    @app.post(f"{ctx.PREFIX}/api/reboot", dependencies=[Depends(_auth)])
    async def _reboot(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        from plugins.qq_agent_adapter import reboot as rb

        # M4（2026-11 评审）：更新窗口内的并发重启会触发 self_update 误回滚
        # （execve 同 PID → boot_ready 永不上当 → 90s 后 reset --hard）。
        # 放在两段确认**之前**：别为一次注定被拒的重启烧掉 confirm nonce。
        blocked = rb.update_block_reason()
        if blocked:
            raise HTTPException(status_code=409, detail=blocked)
        strategy, argv = rb.reboot_plan()
        reason = str(payload.get("reason") or "")
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        if not token or not nonce:
            nonce = secrets.token_hex(8)
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(nonce, "__reboot__", reason),
                    "confirm_nonce": nonce,
                    "strategy": strategy,
                    # 与审计同口径只回 argv[:1]：运维可能把连接串/凭据
                    # 写进 AGENT_REBOOT_CMD 参数（REVIEW L8）
                    "cmd": argv[:1] if argv else [],
                    "expires_in": ctx._WRITE_WINDOW,
                }
            )
        err = ctx._consume_confirm(nonce, token, "__reboot__", reason)
        if err:
            raise HTTPException(status_code=400, detail=err)
        from agentcore.diagnostics import record as _record

        source_ip = ctx._login_client_ip(request)
        _record(
            "reboot_requested",
            by=f"web:{source_ip}",
            source_ip=source_ip,
            strategy=strategy,
            cmd=(argv or [])[:1],
            reason=reason[:80],
        )
        rb.schedule_reboot()
        return JSONResponse(
            {
                "ok": True,
                "strategy": strategy,
                "restart_in_seconds": int(rb.reboot_delay()) + 1,
            }
        )
