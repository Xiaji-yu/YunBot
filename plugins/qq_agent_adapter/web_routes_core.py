"""web routes core 路由实现。

路由通过 ``ctx`` 延迟访问 web 门面，保留运行时 monkeypatch 语义；
本模块不反向 import web，避免循环导入。
"""

from __future__ import annotations

import asyncio
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import quote

try:
    from fastapi.responses import StreamingResponse
except Exception:  # pragma: no cover - 没有 fastapi 的部署
    StreamingResponse = None  # type: ignore[assignment]

from agentcore.backup.db_backup import (
    _backup_lock,
    file_identity_from_fd,
    open_regular_readonly,
)
from agentcore.boolenv import env_bool
from plugins.qq_agent_adapter import web_password, web_twofa
from plugins.qq_agent_adapter.web_common import (
    Depends,
    HTMLResponse,
    HTTPException,
    JSONResponse,
    Query,
    RedirectResponse,
    Request,
)
from plugins.qq_agent_adapter.web_logs import open_log_fd
from plugins.qq_agent_adapter.web_personas import persona_revision

_VERIFY_TIMEOUT_DEFAULT = 60.0


def _login_fail_counting_enabled() -> bool:
    """是否累计登录失败并触发锁定；AGENT_WEB_LOGIN_FAIL_COUNT=0 可关闭（测试环境）。"""
    return env_bool("AGENT_WEB_LOGIN_FAIL_COUNT", True)


def _iter_fd_chunks(fd: int, chunk_size: int = 1 << 20):
    try:
        while True:
            chunk = os.read(fd, chunk_size)
            if not chunk:
                break
            yield chunk
    finally:
        try:
            os.close(fd)
        except OSError:
            pass


def _content_disposition(filename: str) -> str:
    if filename.isascii() and all(ch not in filename for ch in '"\\\r\n'):
        return f'attachment; filename="{filename}"'
    return f"attachment; filename*=utf-8''{quote(filename)}"


def mount(app, _auth, ctx) -> None:
    """只读路由：页面/总览/备份状态/设置/群统计/日志/人格/nudge。"""

    # 认证依赖放 decorator 的 dependencies=（而非参数默认值）：既是 FastAPI
    # 对"只做鉴权的依赖"的惯用法，也避开 bugbear B008。
    #
    # **页面故意不挂 _auth**：它只是登录表单 + JS，本身零机密。若连页面也锁，
    # 未认证用户拿到的就是 401 JSON，永远看不到输入框（鸡生蛋，线上实测）。
    # 数据面（api/overview）仍然强制鉴权。
    @app.get("/", response_class=RedirectResponse)
    async def _root() -> RedirectResponse:
        return RedirectResponse("/agent-beta", headers={"Cache-Control": "no-store"})

    # 旧版使用相对地址 api/...，目录末尾必须带斜杠。
    @app.get(ctx.PREFIX, response_class=RedirectResponse)
    async def _legacy_redirect() -> RedirectResponse:
        return RedirectResponse(f"{ctx.PREFIX}/")

    @app.get(f"{ctx.PREFIX}/", response_class=HTMLResponse)
    async def _page() -> HTMLResponse:
        return HTMLResponse(ctx._PAGE)

    @app.get("/agent-beta", response_class=HTMLResponse)
    @app.get("/agent-beta/{path:path}", response_class=HTMLResponse)
    async def _beta_page() -> HTMLResponse:
        return HTMLResponse(ctx._BETA_PAGE)

    # ---- 登录/登出：原始 web token 唯一能敲的门 ----
    # 无鉴权依赖（本来就用来换会话）；IP 白名单同样约束登录，否则白名单形同
    # 虚设。写面开启时 token + TOTP 双要素；只读部署维持纯 token（2FA 的
    # 引入动机就是保护写面，别给只读部署平添取码负担）。
    @app.post(f"{ctx.PREFIX}/api/login")
    async def _login(request: Request) -> JSONResponse:
        from agentcore.diagnostics import record as _record

        ip = ctx._login_client_ip(request)
        if not ctx._ip_allowed(ip):
            raise HTTPException(status_code=403, detail="source ip not allowed")
        now = int(time.time())
        count_fails = _login_fail_counting_enabled()
        # 线3-L3（REVIEW-63f9444..858afcc）：失败 IP 键的过期清理（对照
        # _used_confirms 的 stale 清理），防 IPv6 轮换/伪造源下键无界增长
        if count_fails:
            stale = [
                k
                for k, v in ctx._login_fails.items()
                if v and max(v) <= now - ctx._LOGIN_FAIL_WINDOW_S
            ]
            for k in stale:
                ctx._login_fails.pop(k, None)
                ctx._login_lock_notified.discard(k)
            if len(ctx._login_fails) > ctx._LOGIN_FAIL_MAX_KEYS:
                overflow = len(ctx._login_fails) - ctx._LOGIN_FAIL_MAX_KEYS
                oldest = sorted(
                    ctx._login_fails.items(),
                    key=lambda kv: max(kv[1]) if kv[1] else 0,
                )[:overflow]
                for k, _v in oldest:
                    ctx._login_fails.pop(k, None)
                    ctx._login_lock_notified.discard(k)

        def _fail_list() -> list:
            fails = [
                t
                for t in ctx._login_fails.get(ip, [])
                if t > now - ctx._LOGIN_FAIL_WINDOW_S
            ]
            ctx._login_fails[ip] = fails
            return fails

        header = request.headers.get("authorization") or ""
        supplied = header[7:].strip() if header[:7].lower() == "bearer " else ""
        token = ctx._web_token()
        if token:
            token_ok, must_change = web_password.verify_login(supplied, token)
        else:
            token_ok, must_change = False, False
        # 线3-L2：无效 token 也计数限速（旧实现可线速刷且逐笔进 recent 面板
        # 刷屏）；锁定（15 分钟 5 次）后统一 429，不再逐笔 record。
        # M10：登录失败/锁定审计必须带来源 IP——锁定本按 IP 记账，事件不带
        # IP 等于取证断链。
        if count_fails and len(_fail_list()) >= ctx._LOGIN_FAIL_LIMIT:
            # 已在锁定态：静默 429（线3-L2）。首次进入锁定态的那一次记取证
            # 事件（H4 语义不变），后续尝试不再逐笔 record。
            if ip not in ctx._login_lock_notified:
                ctx._login_lock_notified.add(ip)
                _record("web_login", ok=False, reason="locked", source_ip=ip)
            raise HTTPException(status_code=429, detail="too_many_attempts")
        if not token_ok:
            if count_fails:
                _fail_list().append(now)
            _record("web_login", ok=False, reason="invalid_token", source_ip=ip)
            raise HTTPException(status_code=401, detail="invalid token")
        if ctx._write_enabled() and web_twofa.is_enabled():
            try:
                payload = await request.json()
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                raise HTTPException(status_code=422, detail="not_an_object")
            code = str((payload or {}).get("totp_code") or "").strip()
            if not code:
                # 没填码不算失败尝试（不计数），只提示需要 2FA
                raise HTTPException(status_code=401, detail="totp_required")
            from agentcore import totp

            if not totp.verify(totp.load_or_create_secret(), code):
                if count_fails:
                    _fail_list().append(now)
                _record("web_login", ok=False, reason="totp_invalid", source_ip=ip)
                raise HTTPException(status_code=401, detail="totp_invalid")
        # 成功登录不进事件流：每次打开页面都会登一次，recent() 面板容量
        # 有限，日常登录会盖掉真正要看的异常（失败/锁定仍记，那是取证信号）。
        # 成功即清零失败计数（含只读部署——旧实现只在写面分支清，typo 几次
        # 后哪怕改对了也会被自己的残留计数锁进 429）。
        ctx._login_fails.pop(ip, None)
        ctx._login_lock_notified.discard(ip)
        sid, ttl = ctx._create_session(ip, must_change=must_change)
        return JSONResponse(
            {
                "session": sid,
                "expires_in": ttl,
                "must_change_password": must_change,
            }
        )

    @app.post(f"{ctx.PREFIX}/api/account/password", dependencies=[Depends(_auth)])
    async def _change_password(request: Request) -> JSONResponse:
        """修改 Web 访问密码；首次登录（must_change）也走这里。"""

        from agentcore.diagnostics import record as _record

        ip = ctx._login_client_ip(request)
        if not ctx._ip_allowed(ip):
            raise HTTPException(status_code=403, detail="source ip not allowed")
        now = int(time.time())
        count_fails = _login_fail_counting_enabled()
        fails = [
            t
            for t in ctx._login_fails.get(ip, [])
            if t > now - ctx._LOGIN_FAIL_WINDOW_S
        ]
        if count_fails and len(fails) >= ctx._LOGIN_FAIL_LIMIT:
            if ip not in ctx._login_lock_notified:
                ctx._login_lock_notified.add(ip)
                _record("web_password_change", ok=False, reason="locked", source_ip=ip)
            raise HTTPException(status_code=429, detail="too_many_attempts")
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        current = payload.get("current_password")
        new = payload.get("new_password")
        if not isinstance(current, str) or not current:
            raise HTTPException(status_code=422, detail="current_password_required")
        ok, _was_initial = web_password.verify_login(current, ctx._web_token())
        if not ok:
            if count_fails:
                fails.append(now)
                ctx._login_fails[ip] = fails
            _record(
                "web_password_change",
                ok=False,
                reason="current_password_invalid",
                source_ip=ip,
            )
            if count_fails and len(fails) >= ctx._LOGIN_FAIL_LIMIT:
                ctx._login_lock_notified.add(ip)
                raise HTTPException(status_code=429, detail="too_many_attempts")
            raise HTTPException(status_code=400, detail="current_password_invalid")
        error = web_password.validate_new_password(new)
        if error:
            raise HTTPException(status_code=422, detail=error)
        assert isinstance(new, str)
        if secrets.compare_digest(new, current):
            raise HTTPException(status_code=422, detail="password_unchanged")
        try:
            web_password.set_password(new)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
        except OSError as e:
            raise HTTPException(status_code=500, detail="password_write_failed") from e
        # 改密成功后让全部旧会话失效，只给当前请求签发新会话。
        ctx._sessions.clear()
        ctx._login_fails.pop(ip, None)
        ctx._login_lock_notified.discard(ip)
        sid, ttl = ctx._create_session(ip, must_change=False)
        _record("web_password_changed", ok=True, source_ip=ip)
        return JSONResponse(
            {
                "ok": True,
                "session": sid,
                "expires_in": ttl,
                "must_change_password": False,
            }
        )

    @app.post(f"{ctx.PREFIX}/api/logout", dependencies=[Depends(_auth)])
    async def _logout(request: Request) -> JSONResponse:
        header = request.headers.get("authorization") or ""
        supplied = header[7:].strip() if header[:7].lower() == "bearer " else ""
        ctx._sessions.pop(supplied, None)
        return JSONResponse({"ok": True})

    @app.get(f"{ctx.PREFIX}/api/overview", dependencies=[Depends(_auth)])
    async def _overview() -> JSONResponse:
        return JSONResponse(await ctx.build_overview())

    # 记忆星云：只读聚合 + 确定性布局；refresh=1 绕过 60 s 缓存（手动刷新按钮）
    @app.get(f"{ctx.PREFIX}/api/memory/nebula", dependencies=[Depends(_auth)])
    async def _nebula(refresh: int = 0) -> JSONResponse:
        return JSONResponse(await ctx.build_nebula(bool(refresh)))

    # 记忆星云·单条详情：点开某个点时才走这里（聚合面不含正文）
    @app.get(f"{ctx.PREFIX}/api/memory/nebula/item", dependencies=[Depends(_auth)])
    async def _nebula_item(kind: str = "", id: str = "") -> JSONResponse:
        item = await ctx.build_nebula_item(kind, id)
        if item is None:
            raise HTTPException(status_code=404, detail="not_found")
        return JSONResponse(item)

    # ---- 备份面（只读 + 显式动作；下载含聊天明文，必须 TOTP 两段确认）----
    @app.get(f"{ctx.PREFIX}/api/backup", dependencies=[Depends(_auth)])
    async def _backup_status() -> JSONResponse:
        return JSONResponse(await ctx.build_backup())

    @app.post(f"{ctx.PREFIX}/api/backup/verify", dependencies=[Depends(_auth)])
    async def _backup_verify(request: Request) -> JSONResponse:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        name = str(payload.get("name") or "")
        cfg = ctx._backup_settings()
        path = ctx._find_backup(ctx._resolve_dir(cfg["dir"]), name)
        if path is None:
            raise HTTPException(status_code=404, detail="backup_not_found")
        if ctx._verify_lock.locked():
            raise HTTPException(status_code=409, detail="verify_running")
        configured_timeout = getattr(ctx, "_VERIFY_TIMEOUT", None)
        if configured_timeout is None:
            configured_timeout = (
                os.getenv("AGENT_WEB_VERIFY_TIMEOUT") or ""
            ).strip() or _VERIFY_TIMEOUT_DEFAULT
        try:
            timeout = float(configured_timeout)
            if not (timeout > 0):
                timeout = _VERIFY_TIMEOUT_DEFAULT
        except (TypeError, ValueError):
            timeout = _VERIFY_TIMEOUT_DEFAULT
        await ctx._verify_lock.acquire()
        release_sync = True
        lock_cm = None
        try:
            directory = ctx._resolve_dir(cfg["dir"])
            if ctx._backup_job["running"]:
                raise HTTPException(status_code=409, detail="backup_running")
            try:
                lock_cm = _backup_lock(directory)
                lock_cm.__enter__()
            except RuntimeError as e:
                raise HTTPException(status_code=409, detail="backup_running") from e
            task = asyncio.create_task(
                asyncio.to_thread(ctx._verify_backup_cached, path)
            )
            try:
                result = await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
            except (TimeoutError, asyncio.CancelledError) as exc:

                def _finish(_task, cm=lock_cm):
                    try:
                        if not _task.cancelled():
                            _task.exception()
                        cm.__exit__(None, None, None)
                    finally:
                        try:
                            ctx._verify_lock.release()
                        except RuntimeError:
                            pass

                task.add_done_callback(_finish)
                release_sync = False
                lock_cm = None
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise HTTPException(status_code=504, detail="verify_timeout") from None
        except ctx.BackupChangedError as e:
            raise HTTPException(status_code=409, detail="backup_changed") from e
        finally:
            if lock_cm is not None:
                lock_cm.__exit__(None, None, None)
            if release_sync:
                ctx._verify_lock.release()
        from agentcore.diagnostics import record as _record

        _record(
            "backup_verify",
            name=name,
            ok=bool(result.get("ok")),
            source_ip=ctx._login_client_ip(request),
        )
        return JSONResponse({"name": name, **result})

    @app.post(f"{ctx.PREFIX}/api/backup/download", dependencies=[Depends(_auth)])
    async def _backup_download(request: Request) -> Any:
        try:
            payload = await request.json()
        except Exception as e:
            raise HTTPException(status_code=422, detail="invalid json") from e
        if not isinstance(payload, dict):
            raise HTTPException(status_code=422, detail="not_an_object")
        name = str(payload.get("name") or "")
        cfg = ctx._backup_settings()
        path = ctx._find_backup(ctx._resolve_dir(cfg["dir"]), name)
        if path is None:
            raise HTTPException(status_code=404, detail="backup_not_found")
        confirm_value = await asyncio.to_thread(
            ctx._backup_confirmation_value, cfg, path
        )
        token = str(payload.get("confirm_token") or "")
        nonce = str(payload.get("confirm_nonce") or "")
        if not token or not nonce:
            nonce = secrets.token_hex(8)
            st = path.stat()
            return JSONResponse(
                {
                    "need_confirm": True,
                    "confirm_token": ctx._confirm_token(
                        nonce, f"backup:download:{name}", confirm_value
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
            f"backup:download:{name}",
            confirm_value,
        )
        if err:
            raise HTTPException(status_code=400, detail=err)
        # 第二段再查一次白名单：第一段到确认之间文件可能已被删/替换。
        path = ctx._find_backup(ctx._resolve_dir(cfg["dir"]), name)
        if path is None:
            raise HTTPException(status_code=404, detail="backup_not_found")
        if (
            await asyncio.to_thread(ctx._backup_confirmation_value, cfg, path)
            != confirm_value
        ):
            raise HTTPException(status_code=409, detail="backup_changed")
        file_identity = await asyncio.to_thread(ctx._backup_file_identity, path)
        config_identity = ctx._backup_config_identity(cfg)
        # 不再在本响应里回文件体：发一次性票据，由浏览器原生 GET 下载。
        ticket = ctx._issue_download_ticket(
            name,
            ctx._login_client_ip(request),
            file_identity=file_identity,
            config_identity=config_identity,
        )
        download_id = ctx._download_ticket_id(ticket)
        cookie_name = ctx._download_cookie_name(download_id)
        resp = JSONResponse(
            {
                "ok": True,
                "name": name,
                "bytes": path.stat().st_size,
                "download_url": (
                    f"{ctx.PREFIX}/api/backup/download/file?download_id={download_id}"
                ),
                "expires_in": ctx._DOWNLOAD_TICKET_TTL,
            }
        )
        resp.set_cookie(
            cookie_name,
            ticket,
            max_age=ctx._DOWNLOAD_TICKET_TTL,
            httponly=True,
            samesite="lax",
            secure=request.url.scheme == "https"
            or (request.headers.get("x-forwarded-proto") or "").lower() == "https",
            path=f"{ctx.PREFIX}/api/backup",
        )
        return resp

    @app.get(f"{ctx.PREFIX}/api/backup/download/file")
    async def _backup_download_file(request: Request) -> Any:
        """一次性票据换文件流：浏览器原生导航下载，不经过 JS Blob。

        故意不加 ``Depends(_auth)``——导航带不上 Authorization 头。票据本身
        由已鉴权会话内确认过的 POST 下发（HttpOnly/单次/90s/绑定文件名与 IP），
        这里仍复核 CIDR 白名单。M51/M52：以 O_RDONLY|O_NOFOLLOW 打开并基于
        同一 fd 做 fstat/内容身份校验后流式输出，不再按路径重开。
        """
        ip = ctx._login_client_ip(request)
        no_store = {"Cache-Control": "no-store"}
        if not ctx._ip_allowed(ip):
            raise HTTPException(
                status_code=403,
                detail="source ip not allowed",
                headers=no_store,
            )
        query_items = list(request.query_params.multi_items())
        if len(query_items) != 1:
            raise HTTPException(
                status_code=422,
                detail="invalid_download_id",
                headers=no_store,
            )
        query_key, download_id = query_items[0]
        if query_key != "download_id" or not ctx._valid_download_id(download_id):
            raise HTTPException(
                status_code=422,
                detail="invalid_download_id",
                headers=no_store,
            )
        cookie_name = ctx._download_cookie_name(download_id)
        ticket = request.cookies.get(cookie_name) or ""
        item = ctx._take_download_ticket(ticket, ip, download_id) if ticket else None
        if not item:
            raise HTTPException(
                status_code=403,
                detail="download_ticket_invalid",
                headers=no_store,
            )
        name = str(item.get("name") or "")
        cfg = ctx._backup_settings()
        if item.get("config_identity") != ctx._backup_config_identity(cfg):
            raise HTTPException(
                status_code=409,
                detail="backup_changed",
                headers=no_store,
            )
        path = ctx._find_backup(ctx._resolve_dir(cfg["dir"]), name)
        if path is None:
            raise HTTPException(
                status_code=404,
                detail="backup_not_found",
                headers=no_store,
            )
        try:
            fd, st = await asyncio.to_thread(open_regular_readonly, path)
        except FileNotFoundError as e:
            raise HTTPException(
                status_code=404,
                detail="backup_not_found",
                headers=no_store,
            ) from e
        except OSError as e:
            raise HTTPException(
                status_code=409,
                detail="backup_changed",
                headers=no_store,
            ) from e
        try:
            identity = await asyncio.to_thread(file_identity_from_fd, fd, st)
            if item.get("file_identity") != identity:
                raise HTTPException(
                    status_code=409,
                    detail="backup_changed",
                    headers=no_store,
                )
            from agentcore.diagnostics import record as _record

            _record(
                "backup_download",
                name=name,
                bytes=st.st_size,
                source_ip=ip,
            )
            resp = StreamingResponse(
                _iter_fd_chunks(fd),
                media_type=(
                    "application/octet-stream"
                    if name.endswith(".age")
                    else "application/gzip"
                ),
                headers={
                    "Cache-Control": "no-store",
                    "Content-Disposition": _content_disposition(name),
                    "Content-Length": str(st.st_size),
                },
            )
            fd = -1  # ownership transferred to streaming generator
        finally:
            if fd >= 0:
                try:
                    os.close(fd)
                except OSError:
                    pass
        resp.delete_cookie(cookie_name, path=f"{ctx.PREFIX}/api/backup")
        return resp

    @app.get(f"{ctx.PREFIX}/api/settings", dependencies=[Depends(_auth)])
    async def _settings() -> JSONResponse:
        return JSONResponse(await ctx.build_settings())

    @app.get(f"{ctx.PREFIX}/api/group-stats", dependencies=[Depends(_auth)])
    async def _group_stats() -> JSONResponse:
        return JSONResponse(await ctx.build_group_stats())

    @app.get(f"{ctx.PREFIX}/api/logs/files", dependencies=[Depends(_auth)])
    async def _log_files() -> JSONResponse:
        return JSONResponse(ctx.list_log_files())

    @app.get(f"{ctx.PREFIX}/api/logs", dependencies=[Depends(_auth)])
    async def _logs(
        file: str = "agent.log",
        bytes: int | None = Query(default=None, alias="bytes"),
        after: int = 0,
        level: str = "",
        module: str = "",
        grep: str = "",
        generation: str = "",
        file_identity: str = "",
        identity: str = "",
    ) -> JSONResponse:
        if len(grep) > ctx._LOG_GREP_MAX:
            raise HTTPException(status_code=400, detail="grep too long")
        raw_levels = [x.strip().upper() for x in level.split(",") if x.strip()]
        invalid = [lv for lv in raw_levels if lv not in ctx._LOG_LEVELS]
        if invalid:
            raise HTTPException(status_code=422, detail="invalid_level")
        levels = tuple(dict.fromkeys(raw_levels))
        return JSONResponse(
            ctx.read_log_window(
                file,
                window=bytes if bytes else ctx._LOG_WINDOW_DEFAULT,
                after=after,
                levels=levels,
                module=module.strip()[:80],
                grep=grep.strip(),
                generation=generation or file_identity or identity,
            )
        )

    @app.get(f"{ctx.PREFIX}/api/logs/download", dependencies=[Depends(_auth)])
    async def _log_download(request: Request, file: str = "agent.log"):
        safe = ctx._safe_log_name(file)
        if safe is None:
            raise HTTPException(status_code=400, detail="invalid log file name")
        path = ctx._log_dir() / safe
        try:
            fd, st = open_log_fd(path)
        except FileNotFoundError as e:
            raise HTTPException(status_code=404, detail="log file not found") from e
        except OSError as e:
            # symlink/非普通文件/打开瞬间变化：拒绝，不区分细节
            raise HTTPException(status_code=404, detail="log file not found") from e
        size = st.st_size
        if size > ctx._LOG_DOWNLOAD_MAX:
            try:
                os.close(fd)
            except OSError:
                pass
            raise HTTPException(
                status_code=400,
                detail=f"log file too large: {size} bytes",
            )
        # 下载是显著动作且含消息正文：留审计（只记文件名与字节数）
        from agentcore.diagnostics import record as _record

        _record(
            "logs_downloaded",
            file=safe,
            size=size,
            source_ip=ctx._login_client_ip(request),
        )
        return StreamingResponse(
            _iter_fd_chunks(fd),
            media_type="text/plain; charset=utf-8",
            headers={
                "Cache-Control": "no-store",
                "Content-Disposition": _content_disposition(safe),
                "Content-Length": str(size),
            },
        )

    @app.get(f"{ctx.PREFIX}/api/personas", dependencies=[Depends(_auth)])
    async def _personas() -> JSONResponse:
        pm = ctx._persona_manager()
        mem = ctx._memory_store()
        if pm is not None:
            pm.refresh()
        effective_default = pm.default() if pm is not None else None
        items = []
        for p in pm.list() if pm is not None else []:
            try:
                mtime = Path(p.file).stat().st_mtime
            except OSError:
                mtime = None
            items.append(
                {
                    "name": p.name,
                    "description": p.description,
                    "default": p.default,
                    "effective_default": (
                        effective_default is not None
                        and effective_default.name == p.name
                    ),
                    "revision": persona_revision(p),
                    "mtime": mtime,
                }
            )
        groups: list[dict] = []
        known: set[str] = set()
        if mem is not None:
            try:
                gp = await mem.list_group_personas()
                groups = [
                    {"group_id": g, "persona": per} for g, per in sorted(gp.items())
                ]
            except Exception:
                groups = []
            try:
                known.update(await mem.list_known_group_ids())
            except Exception:
                pass
        # 群统计白名单里的群也作为建议（可能还没有会话记录）
        try:
            from agentcore.groupstats.config import allowed_groups

            known.update(allowed_groups())
        except Exception:
            pass
        return JSONResponse(
            {
                "personas": items,
                "dir": str(pm.dir) if pm is not None else None,
                "write_enabled": ctx._write_enabled(),
                "effective_default_known": pm is not None,
                "effective_default": (
                    effective_default.name if effective_default is not None else None
                ),
                "group_personas": groups,
                "known_groups": sorted(known),
            }
        )

    @app.get(
        f"{ctx.PREFIX}/api/personas/detail/{{name}}", dependencies=[Depends(_auth)]
    )
    async def _persona_detail(name: str) -> JSONResponse:
        pm = ctx._persona_manager()
        # get 内部过 _NAME_RE：非法名（含路径字符）直接 None → 404，不碰盘
        if pm is not None:
            pm.refresh()
        p = pm.get(name) if pm is not None else None
        if p is None:
            raise HTTPException(status_code=404, detail="persona_not_found")
        effective_default = pm.default() if pm is not None else None
        return JSONResponse(
            {
                "name": p.name,
                "description": p.description,
                "default": p.default,
                "effective_default": (
                    effective_default is not None and effective_default.name == p.name
                ),
                "revision": persona_revision(p),
                "body": p.body,
            }
        )

    # ---- 主动联系（nudge）只读状态：与 overview/backup 同口径，不随写面门禁 ----
    @app.get(f"{ctx.PREFIX}/api/nudge", dependencies=[Depends(_auth)])
    async def _nudge_status() -> JSONResponse:
        return JSONResponse(await ctx.build_nudge())
